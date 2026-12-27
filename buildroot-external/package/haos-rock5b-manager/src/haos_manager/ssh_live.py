from __future__ import annotations

import base64
import contextlib
import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
import math
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile
import time

from .auth import private_json, verify_password
from .host import Rejected, Store, fields, integer, text
from .ssh import ConnectionProof, LIVE_PHASES
from .ssh_keys import parse_public_key


DEFAULT_PORT = 22222
AUTHORIZED_KEYS = Path("/root/.ssh/authorized_keys")
# The root filesystem is read-only EROFS without a writable /etc overlay; only the data partition persists.
DISABLED_MARKER = Path("/mnt/data/haos-manager/ssh-disabled")
BOOT_CONFIG = Path("/mnt/boot/CONFIG")
USB_LINK = Path("/dev/disk/by-label/CONFIG")
USB_MOUNT = Path("/mnt/config")
SYSTEMCTL = "/usr/bin/systemctl"
JOURNALCTL = "/usr/bin/journalctl"
DROPBEAR_UNIT = "dropbear.service"
_AUTH_LINE = re.compile(
    r"Pubkey auth succeeded for 'root' with (\S+) key (SHA256:[A-Za-z0-9+/]+) from (\S+):(\d+)"
)
_IP = re.compile(r"[0-9A-Fa-f:.]{3,45}")
_ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": "/root"}


def _run(argv: list[str], timeout: float = 10) -> str:
    if argv[0] not in (SYSTEMCTL, JOURNALCTL) or len(argv) > 24:
        raise Rejected("SSH 宿主命令不在允许清单内")
    try:
        result = subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
            check=False, shell=False, close_fds=True, cwd="/", env=_ENV,
        )
    except (OSError, subprocess.SubprocessError):
        raise Rejected("SSH 宿主命令不可用") from None
    if result.returncode != 0:
        raise Rejected("SSH 宿主命令执行失败")
    return result.stdout.decode("utf-8", "replace")


def _listen_ports() -> list[int]:
    ports = set()
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) > 3 and parts[3] == "0A":
                try:
                    ports.add(int(parts[1].rsplit(":", 1)[1], 16))
                except (ValueError, IndexError):
                    continue
    return sorted(ports)


class LiveSSH:
    """Production SSH transactions against the real HAOS Dropbear and overlay paths."""

    TTL = 300
    PREVIEW_TTL = 120

    def __init__(self, store: Store, clock=time.monotonic,
                 authorized_keys: Path = AUTHORIZED_KEYS, boot_config: Path = BOOT_CONFIG,
                 usb_link: Path = USB_LINK, usb_mount: Path = USB_MOUNT,
                 boot_id_path: Path = Path("/proc/sys/kernel/random/boot_id"),
                 disabled_marker: Path = DISABLED_MARKER):
        if store.fixture:
            raise Rejected("LiveSSH requires a private production store")
        self.store = store
        self.clock = clock
        self.authorized_keys = Path(authorized_keys)
        self.disabled_marker = Path(disabled_marker)
        self.boot_config = Path(boot_config)
        self.usb_link = Path(usb_link)
        self.usb_mount = Path(usb_mount)
        self.boot_id_path = Path(boot_id_path)
        self.previews = {}
        try:
            self.boot_id = self.boot_id_path.read_text().strip() or secrets.token_hex(16)
        except OSError:
            self.boot_id = secrets.token_hex(16)
        if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", self.boot_id):
            self.boot_id = secrets.token_hex(16)

    @contextlib.contextmanager
    def lock(self):
        self.store._check()
        path = self.store.directory / "ssh.lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _configuration(self, config):
        if type(config) is not dict or type(config.get("enabled")) is not bool:
            raise Rejected("invalid SSH persistent configuration")
        if config.get("port") != DEFAULT_PORT:
            raise Rejected("生产 SSH 端口固定为官方 22222；自定义端口需镜像级 overlay，暂不支持")
        keys = config.get("keys")
        if type(keys) is not list or not 0 <= len(keys) <= 8:
            raise Rejected("invalid SSH key state")
        if config["enabled"] and not keys:
            raise Rejected("启用 SSH 必须至少有一把公钥")
        fingerprints = set()
        for key in keys:
            if type(key) is not dict or type(key.get("verified")) is not bool or type(key.get("readonly")) is not bool:
                raise Rejected("invalid SSH key metadata")
            parsed = parse_public_key(key.get("line"))
            if any(parsed[name] != key.get(name) for name in parsed) or parsed["fingerprint"] in fingerprints:
                raise Rejected("invalid SSH key identity")
            text(key.get("source"), r"manager|host", 16)
            fingerprints.add(parsed["fingerprint"])
        return config

    def _validate_state(self, value):
        if type(value) is not dict or type(value.get("version")) is not int or value["version"] != 1:
            raise Rejected("invalid SSH state version")
        integer(value.get("revision"), 0, 2**53 - 1)
        for name in ("committed", "effective"):
            self._configuration(value.get(name))
        ports = value.get("ports")
        if ports != ([DEFAULT_PORT] if value["effective"]["enabled"] else []):
            raise Rejected("invalid SSH port state")
        if "explicit" in value and type(value["explicit"]) is not bool:
            raise Rejected("invalid SSH state origin")
        return value

    @staticmethod
    def _explicit(state):
        # 旧版状态文件没有 origin 字段：经过过事务（revision>0）即视为用户明确提交。
        return state["explicit"] if "explicit" in state else state["revision"] > 0

    def _read_keys(self):
        try:
            fd = os.open(self.authorized_keys, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or info.st_mode & 0o077 or info.st_size > 65536):
                raise Rejected("authorized_keys 权限或大小无效")
            raw = handle.read(65537)
        lines = []
        for entry in raw.decode("utf-8", "replace").splitlines():
            entry = entry.strip()
            if not entry or entry.startswith("#"):
                continue
            lines.append(parse_public_key(entry))
        if len(lines) > 8 or len({item["fingerprint"] for item in lines}) != len(lines):
            raise Rejected("authorized_keys 条目过多或指纹重复")
        return lines

    def _service_active(self):
        try:
            return _run([SYSTEMCTL, "is-active", DROPBEAR_UNIT]).strip() == "active"
        except Rejected:
            return False

    def _marker_present(self):
        try:
            info = self.disabled_marker.stat()
            return stat.S_ISREG(info.st_mode) and info.st_size > 0
        except OSError:
            return False

    def _sync_marker(self, enabled):
        # 官方 dropbear.service 以 authorized_keys 非空为开机条件；停用必须落到持久标记，否则重启即复活。
        target = self.disabled_marker
        if target.is_symlink():
            raise Rejected("SSH 停用标记不能是符号链接")
        if enabled:
            try:
                os.unlink(target)
            except FileNotFoundError:
                pass
            if self._marker_present():
                raise Rejected("SSH 停用标记未能移除")
            return
        target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".ssh-disabled-", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(b"disabled\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o644)
            os.chown(temporary, 0, 0)
            os.replace(temporary, target)
            if not self._marker_present():
                raise Rejected("SSH 停用标记写入后回读失败")
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _sources(self):
        result = []
        try:
            boot_present = self.boot_config.exists()
            boot_readable = True
            boot_keys = None
            if boot_present:
                candidate = self.boot_config / "authorized_keys"
                if candidate.exists():
                    raw = candidate.read_bytes()
                    if len(raw) > 65536:
                        raise Rejected("CONFIG public key input exceeds limit")
                    boot_keys = raw.decode("utf-8", "replace")
        except OSError:
            boot_present, boot_readable, boot_keys = True, False, None
        result.append({"id": "boot-config", "present": boot_present, "readable": boot_readable,
                       "digest": hashlib.sha256((boot_keys or "").encode()).hexdigest(),
                       "has_keys": boot_keys is not None})
        try:
            readable = Path(self.usb_link.parent).is_dir()
            mounted = False
            for line in Path("/proc/mounts").read_text().splitlines():
                if line.split()[1] == str(self.usb_mount):
                    mounted = True
                    break
            usb_present = self.usb_link.exists() or mounted
            usb_keys = None
            if usb_present and readable:
                candidate = self.usb_mount / "authorized_keys"
                if candidate.exists():
                    raw = candidate.read_bytes()
                    if len(raw) > 65536:
                        raise Rejected("CONFIG public key input exceeds limit")
                    usb_keys = raw.decode("utf-8", "replace")
        except (OSError, IndexError):
            usb_present, readable, usb_keys = True, False, None
        result.append({"id": "usb-config", "present": usb_present, "readable": readable,
                       "digest": hashlib.sha256((usb_keys or "").encode()).hexdigest(),
                       "has_keys": usb_keys is not None})
        return sorted(result, key=lambda item: item["id"])

    def _source_revision(self):
        return hashlib.sha256(repr(self._sources()).encode()).hexdigest()

    def _check_sources(self):
        for source in self._sources():
            if not source["readable"] or source["present"]:
                raise Rejected("CONFIG来源存在或不可确认；官方导入可能覆盖公钥，缺少authorized_keys时也会删除公钥并停止SSH")

    def _state(self):
        value = self.store.read("ssh-state.json", "missing")
        if value == "missing":
            if self.store.read("ssh-transaction.json", "missing") != "missing":
                raise Rejected("SSH state missing with recovery record")
            keys = [{**item, "source": "host", "verified": True, "readonly": False}
                    for item in self._read_keys()]
            enabled = bool(keys) and self._service_active()
            config = {"enabled": enabled, "port": DEFAULT_PORT, "keys": keys}
            # 首次观测只记录现状（开机时 dropbear 可能尚未启动），不能当作用户明确停用。
            value = {"version": 1, "revision": 0, "explicit": False, "committed": config,
                     "effective": copy.deepcopy(config),
                     "ports": [DEFAULT_PORT] if enabled else []}
            self.store.write("ssh-state.json", value)
        return self._validate_state(value)

    def _candidate(self, changes, old):
        fields(changes, {"enabled", "port", "add_keys", "remove_keys"})
        if not changes:
            raise Rejected("empty SSH changes")
        if "enabled" in changes and type(changes["enabled"]) is not bool:
            raise Rejected("SSH enabled must be boolean")
        if changes.get("enabled") is False and set(changes) != {"enabled"}:
            raise Rejected("停用SSH必须单独操作，不与端口或公钥变更合并")
        if "port" in changes:
            raise Rejected("生产 SSH 端口固定为官方 22222；自定义端口需镜像级 overlay，暂不支持")
        candidate = copy.deepcopy(old)
        if "enabled" in changes:
            candidate["enabled"] = changes["enabled"]
        for name in ("add_keys", "remove_keys"):
            if name in changes and (type(changes[name]) is not list or not 1 <= len(changes[name]) <= 8):
                raise Rejected("invalid SSH key change list")
        additions = []
        existing = {key["fingerprint"]: key for key in old["keys"]}
        for line in changes.get("add_keys", []):
            key = {**parse_public_key(line), "source": "manager", "verified": False, "readonly": False}
            if key["fingerprint"] in existing or key["fingerprint"] in additions:
                raise Rejected("duplicate SSH key fingerprint")
            additions.append(key["fingerprint"])
            candidate["keys"].append(key)
        removals = changes.get("remove_keys", [])
        if len(set(removals)) != len(removals):
            raise Rejected("duplicate SSH key removal")
        for fingerprint in removals:
            text(fingerprint, r"SHA256:[A-Za-z0-9+/]{43}", 50)
            if fingerprint not in existing or existing[fingerprint]["readonly"]:
                raise Rejected("公钥不存在或属于不可接管的外部条目")
        candidate["keys"] = [key for key in candidate["keys"] if key["fingerprint"] not in removals]
        if not 0 <= len(candidate["keys"]) <= 8 or len(old["keys"]) + len(additions) > 8:
            raise Rejected("试运行公钥总数不得超过8把")
        if candidate["enabled"]:
            if not candidate["keys"]:
                raise Rejected("必须保留有效公钥，不能清空 authorized_keys")
            if not any(key["verified"] for key in candidate["keys"]) and not additions:
                raise Rejected("不能删除最后一把已验证救援公钥；先新增并验证替代公钥")
        if not candidate["enabled"] and (additions or removals):
            raise Rejected("公钥变更须先启用SSH并通过新连接验证")
        self._configuration(candidate)
        if candidate == old:
            raise Rejected("SSH configuration is unchanged")
        expected = additions or [key["fingerprint"] for key in candidate["keys"] if key["verified"]]
        return candidate, expected

    def _view(self, transaction):
        if transaction is None:
            return None
        view = {"id": transaction["id"], "phase": transaction["phase"],
                "remaining_seconds": max(0, math.ceil(transaction["deadline"] - self.clock())) if transaction["phase"] in LIVE_PHASES else 0,
                "old_port": transaction["old"]["committed"]["port"], "new_port": transaction["candidate"]["port"],
                "restored": transaction.get("restored"), "reason": transaction.get("reason", "")}
        if transaction["phase"] in LIVE_PHASES:
            view["step"], view["steps"] = self._steps(transaction)
        return view

    def snapshot(self):
        with self.lock():
            self._expire_locked()
            transaction = self._transaction()
            live = transaction is not None and transaction["phase"] in LIVE_PHASES | {"recovery_required"}
            sources = [{"id": item["id"], "present": item["present"], "readable": item["readable"],
                        "reason": "CONFIG会覆盖或删除公钥并启停SSH" if item["present"] else
                                  "CONFIG来源不可确认，拒绝写入" if not item["readable"] else "未发现CONFIG来源"}
                       for item in self._sources()]
            conflict = any(source["present"] or not source["readable"] for source in sources)
            try:
                keys = self._read_keys()
                active = self._service_active()
                ports = [DEFAULT_PORT] if active and DEFAULT_PORT in _listen_ports() else []
            except (Rejected, OSError):
                return {"ok": False, "readonly": True, "supported": False, "fixture": False,
                        "status": "unavailable", "reason": "宿主 authorized_keys 读取或权限校验失败；拒绝写入",
                        "enabled": None, "port": None, "listening_ports": [], "configured": {},
                        "public_keys": [], "sources": sources, "pending": self._view(transaction) if live else None,
                        "last_transaction": self._view(transaction) if transaction and not live else None}
            try:
                state = self._state()
                committed = state["committed"]
            except (Rejected, OSError):
                committed = {"enabled": active, "port": DEFAULT_PORT, "keys": keys}
                state = {"revision": 0}
            stored = {key["fingerprint"]: key for key in committed["keys"]}
            public_keys = []
            for item in keys:
                meta = stored.get(item["fingerprint"], {})
                public_keys.append({**item, "source": meta.get("source", "host"),
                                    "verified": meta.get("verified", True), "readonly": meta.get("readonly", False)})
            verified = [key for key in public_keys if key["verified"]]
            for key in public_keys:
                key["protected"] = key["verified"] and len(verified) == 1
            return {"ok": True, "fixture": False, "supported": not conflict, "readonly": conflict,
                    "reason": "CONFIG来源冲突，拒绝写入" if conflict else "真实 Dropbear 事务；公钥认证，端口固定 22222；停用写入持久标记，重启后保持",
                    "status": "active" if active else "inactive", "enabled": active,
                    "port": DEFAULT_PORT, "listening_ports": ports, "revision": state["revision"],
                    "configured": {"enabled": committed["enabled"], "port": committed["port"]},
                    "public_keys": public_keys, "sources": sources,
                    "boot_policy": {"marker": str(self.disabled_marker), "marker_present": self._marker_present(),
                                    "policy": "官方 dropbear.service 开机以 authorized_keys 非空为条件；镜像内置 drop-in 在停用标记存在时跳过启动"},
                    "purge_available": (not active) and (not live) and (not conflict) and bool(keys or committed["keys"]),
                    "pending": self._view(transaction) if live else None,
                    "last_transaction": self._view(transaction) if transaction and not live else None}

    def preview(self, changes):
        with self.lock():
            self._expire_locked()
            transaction = self._transaction()
            if transaction and transaction["phase"] in LIVE_PHASES | {"recovery_required"}:
                raise Rejected("已有SSH事务，先确认或恢复，不得重复提交")
            self._check_sources()
            state = self._state()
            candidate, expected = self._candidate(changes, state["committed"])
            diff = {key: {"old": state["committed"][key], "new": candidate[key]}
                    for key in ("enabled", "port") if candidate[key] != state["committed"][key]}
            old_keys = {key["fingerprint"] for key in state["committed"]["keys"]}
            new_keys = {key["fingerprint"] for key in candidate["keys"]}
            diff.update(add_keys=sorted(new_keys - old_keys), remove_keys=sorted(old_keys - new_keys))
            now = self.clock()
            self.previews = {key: val for key, val in self.previews.items() if val["expires"] > now}
            if len(self.previews) >= 8:
                raise Rejected("SSH preview limit exceeded")
            token = secrets.token_urlsafe(32)
            self.previews[token] = {"expires": now + self.PREVIEW_TTL, "revision": state["revision"],
                                    "source_revision": self._source_revision(),
                                    "candidate": candidate, "expected": expected}
            return {"ok": True, "fixture": False, "supported": True, "readonly": False, "preview_token": token,
                    "revision": state["revision"], "diff": diff, "expires_in": self.PREVIEW_TTL,
                    "reason": "真实 Dropbear 预览；应用后仍须新 SSH 连接确认"}

    def _transaction(self):
        value = self.store.read("ssh-transaction.json", "missing")
        if value == "missing":
            return None
        if type(value) is not dict or type(value.get("version")) is not int or value["version"] != 1:
            raise Rejected("invalid SSH transaction version")
        text(value.get("id"), r"[a-f0-9]{32}", 32)
        phase = value.get("phase")
        if phase not in LIVE_PHASES | {"committed", "rolled_back", "recovery_required"}:
            raise Rejected("invalid SSH transaction phase")
        if type(value.get("deadline")) not in (int, float) or not math.isfinite(value["deadline"]):
            raise Rejected("invalid SSH transaction deadline")
        old = self._validate_state(value.get("old"))["committed"]
        candidate = self._configuration(value.get("candidate"))
        kind = value.get("kind")
        if kind not in {"disable", "configure"} or candidate["enabled"] != (kind == "configure"):
            raise Rejected("invalid SSH transaction intent")
        if kind == "disable" and (not old["enabled"] or any(candidate[name] != old[name] for name in ("port", "keys"))):
            raise Rejected("invalid SSH disable transaction")
        if phase in {"trial", "final", "disable"} and (phase == "disable") != (kind == "disable"):
            raise Rejected("invalid SSH confirmation transport")
        expected = value.get("expected")
        fingerprints = {key["fingerprint"] for key in candidate["keys"]}
        if type(expected) is not list or not 1 <= len(expected) <= 8:
            raise Rejected("invalid SSH expected keys")
        for fingerprint in expected:
            text(fingerprint, r"SHA256:[A-Za-z0-9+/]{43}", 50)
            if fingerprint not in fingerprints:
                raise Rejected("invalid SSH expected key identity")
        if len(set(expected)) != len(expected):
            raise Rejected("duplicate SSH expected key identity")
        text(value.get("boot_id"), r"[A-Za-z0-9-]{1,64}", 64)
        text(value.get("source_revision"), r"[a-f0-9]{64}", 64)
        if value.get("first_session") is not None:
            text(value["first_session"], r"[a-f0-9]{32}", 32)
        if phase in {"trial", "final", "disable"}:
            text(value.get("code_hash"), r"[a-f0-9]{64}", 64)
            text(value.get("generation"), r"[a-f0-9]{32}", 32)
            if type(value.get("phase_started")) not in (int, float) or not math.isfinite(value["phase_started"]):
                raise Rejected("invalid SSH phase time")
            if "phase_started_wall" in value and (type(value["phase_started_wall"]) not in (int, float)
                                                 or not math.isfinite(value["phase_started_wall"])):
                raise Rejected("invalid SSH phase wall time")
            if phase == "final" and value.get("first_session") is None:
                raise Rejected("missing SSH first connection identity")
        if phase == "rolled_back":
            if value.get("restored") is not True:
                raise Rejected("invalid SSH restoration evidence")
            state = self._state()
            if state["committed"] != old or state["effective"] != old or state["ports"] != ([DEFAULT_PORT] if old["enabled"] else []):
                raise Rejected("SSH restoration does not match current state")
        if phase == "recovery_required" and value.get("restored") is not False:
            raise Rejected("invalid SSH recovery evidence")
        return value

    def _challenge(self, transaction):
        code = secrets.token_hex(16)
        transaction["code_hash"] = hashlib.sha256(code.encode()).hexdigest()
        transaction["generation"] = secrets.token_hex(16)
        transaction["phase_started"] = self.clock()
        transaction["phase_started_wall"] = time.time()
        self.store.write("ssh-transaction.json", transaction)
        return code

    def _steps(self, transaction):
        if transaction["phase"] == "disable":
            return 1, 1
        steps = transaction.get("steps")
        if steps not in (1, 2):
            steps = 2
        return (2 if transaction["phase"] == "final" else 1), steps

    def _pending_result(self, transaction, code):
        step, steps = self._steps(transaction)
        if transaction["phase"] == "disable":
            reason = "真实 Dropbear 试运行，尚未提交；须重新输入管理员密码确认停用，提交后写入持久停用标记（重启后仍停用）"
        elif transaction["phase"] == "trial" and steps == 1:
            reason = "真实 Dropbear 试运行，尚未提交（第 1/1 步）；须从新 SSH 连接运行 haos-manager ssh-confirm 确认"
        elif transaction["phase"] == "trial":
            reason = "真实 Dropbear 试运行，尚未提交（第 1/2 步）；须从新 SSH 连接运行 haos-manager ssh-confirm 确认。若返回 awaiting_confirmation 与新确认码，表示进入收口阶段，须再建一条新 SSH 连接确认第 2/2 步"
        else:
            reason = "真实 Dropbear 收口阶段，尚未提交（第 2/2 步）；须用与上一次不同的新 SSH 连接运行 haos-manager ssh-confirm 完成提交"
        return {"ok": True, "status": "awaiting_confirmation", "fixture": False,
                "transaction": self._view(transaction), "confirmation_code": code,
                "step": step, "steps": steps, "reason": reason}

    def _write_keys(self, lines):
        target = self.authorized_keys
        if target.is_symlink() or not target.parent.is_dir():
            raise Rejected("authorized_keys 路径无效")
        fd, temporary = tempfile.mkstemp(prefix=".authorized_keys-", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(("\n".join(lines) + "\n").encode("utf-8") if lines else b"")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o600)
            os.chown(temporary, 0, 0)
            os.replace(temporary, target)
            directory_fd = os.open(target.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _install_host(self, state, candidate, ports, stage):
        if stage == "write_trial":
            self._check_sources()
        self._write_keys([key["line"] for key in candidate["keys"]])
        self._sync_marker(candidate["enabled"])
        if candidate["enabled"]:
            _run([SYSTEMCTL, "start", DROPBEAR_UNIT])
        else:
            _run([SYSTEMCTL, "stop", DROPBEAR_UNIT])
        actual = [item["fingerprint"] for item in self._read_keys()]
        expected = [key["fingerprint"] for key in candidate["keys"]]
        if actual != expected or self._service_active() != candidate["enabled"]:
            raise Rejected("SSH 宿主写入或回读失败")
        state["effective"] = copy.deepcopy(candidate)
        state["ports"] = ports
        self.store.write("ssh-state.json", state)

    def apply(self, preview_token, confirm):
        with self.lock():
            self._expire_locked()
            if confirm is not True:
                raise Rejected("必须明确确认SSH失联风险")
            text(preview_token, r"[A-Za-z0-9_-]{43}", 43)
            preview = self.previews.pop(preview_token, None)
            state = self._state()
            transaction = self._transaction()
            if transaction and transaction["phase"] in LIVE_PHASES | {"recovery_required"}:
                raise Rejected("已有SSH事务")
            if not preview or preview["expires"] <= self.clock() or preview["revision"] != state["revision"] or preview["source_revision"] != self._source_revision():
                raise Rejected("SSH预览过期或状态/CONFIG来源变化")
            self._check_sources()
            candidate = preview["candidate"]
            if state["revision"] >= 2**53 - 3:
                raise Rejected("SSH revision exhausted")
            transaction = {"version": 1, "id": secrets.token_hex(16), "phase": "armed",
                           "kind": "configure" if candidate["enabled"] else "disable", "old": copy.deepcopy(state),
                           "candidate": candidate, "expected": preview["expected"], "deadline": self.clock() + self.TTL,
                           "boot_id": self.boot_id, "source_revision": self._source_revision(), "first_session": None}
            self.store.write("ssh-transaction.json", transaction)
            try:
                state["revision"] += 1
                if not candidate["enabled"]:
                    trial = candidate
                    ports = []
                    transaction["phase"] = "disable"
                else:
                    trial = copy.deepcopy(candidate)
                    trial["keys"] = copy.deepcopy(state["committed"]["keys"]) + [
                        key for key in trial["keys"] if key["fingerprint"] not in {k["fingerprint"] for k in state["committed"]["keys"]}]
                    ports = [DEFAULT_PORT]
                    transaction["phase"] = "trial"
                transaction["steps"] = 1 if not candidate["enabled"] else (2 if [key["line"] for key in trial["keys"]] != [key["line"] for key in candidate["keys"]] else 1)
                code = self._challenge(transaction)
                self._install_host(state, trial, ports, "write_trial")
                return self._pending_result(transaction, code)
            except (OSError, Rejected):
                return {**self._rollback(transaction, "SSH应用或回读失败"), "ok": False}

    def confirm(self, transaction_id, code, proof: ConnectionProof):
        with self.lock():
            return self._confirm_locked(transaction_id, code, proof)

    def _confirm_locked(self, transaction_id, code, proof: ConnectionProof):
            self._expire_locked()
            transaction = self._transaction()
            text(transaction_id, r"[a-f0-9]{32}", 32)
            text(code, r"[a-f0-9]{32}", 32)
            if not transaction or transaction["id"] != transaction_id or transaction["phase"] not in {"trial", "final", "disable"}:
                raise Rejected("SSH事务不存在或不等待确认")
            if not hmac.compare_digest(hashlib.sha256(code.encode()).hexdigest(), transaction["code_hash"]):
                raise Rejected("SSH确认码无效")
            if self._source_revision() != transaction["source_revision"]:
                raise Rejected("CONFIG来源已变化，不能提交SSH事务")
            self._check_sources()
            transport = "https" if transaction["phase"] == "disable" else "ssh"
            if not isinstance(proof, ConnectionProof) or proof.authenticated is not True or proof.transport != transport:
                raise Rejected("缺少独立认证连接证明")
            # journal 时间戳只到整秒：认证与挑战同秒时换算的 mono 会略早于 phase_started，允许 1 秒容差。
            if proof.boot_id != transaction["boot_id"] or proof.generation != transaction["generation"] or not isinstance(proof.started_mono, (int, float)) or not math.isfinite(proof.started_mono) or not transaction["phase_started"] - 1 < proof.started_mono <= self.clock():
                raise Rejected("旧会话或无效连接不能确认SSH配置")
            text(proof.session_id, r"[a-f0-9]{32}", 32)
            if proof.session_id == transaction["first_session"]:
                raise Rejected("最终确认须建立收口后的新连接")
            if transport == "ssh" and (type(proof.port) is not int or proof.port != DEFAULT_PORT or proof.fingerprint not in transaction["expected"]):
                raise Rejected("目标公钥认证证明不匹配")
            state = self._state()
            candidate = transaction["candidate"]
            if transport == "ssh":
                for key in candidate["keys"]:
                    if key["fingerprint"] == proof.fingerprint:
                        key["verified"] = True
            final_ports = [DEFAULT_PORT] if candidate["enabled"] else []
            effective_lines = [key["line"] for key in state["effective"]["keys"]]
            final_lines = [key["line"] for key in candidate["keys"]]
            try:
                if transaction["phase"] == "trial" and (state["ports"] != final_ports or effective_lines != final_lines):
                    transaction["first_session"] = proof.session_id
                    transaction["phase"] = "final"
                    code = self._challenge(transaction)
                    self._install_host(state, candidate, final_ports, "write_final")
                    return self._pending_result(transaction, code)
                self._install_host(state, candidate, final_ports, "write_final")
                state["committed"] = copy.deepcopy(candidate)
                state["explicit"] = True
                state["revision"] += 1
                self.store.write("ssh-state.json", state)
                transaction["phase"] = "committed"
                transaction["code_hash"] = ""
                transaction["reason"] = "真实 Dropbear 事务完成"
                self.store.write("ssh-transaction.json", transaction)
                return {"ok": True, "fixture": False, "status": "committed", "transaction": self._view(transaction)}
            except (OSError, Rejected):
                return {**self._rollback(transaction, "SSH收口或提交失败"), "ok": False}

    def confirm_disable(self, transaction_id, code, password):
        if not isinstance(password, str) or not 0 < len(password) <= 256:
            raise Rejected("停用 SSH 须重新输入管理员密码")
        record = private_json(self.store.directory / "admin.json")
        if not verify_password(record, record.get("username", ""), password):
            raise Rejected("管理员密码无效")
        with self.lock():
            transaction = self._transaction()
            if not transaction or transaction["phase"] != "disable" or transaction["id"] != transaction_id:
                raise Rejected("SSH停用事务不存在或不等待确认")
            proof = ConnectionProof("https", transaction["boot_id"], transaction["generation"],
                                    secrets.token_hex(16), self.clock(), None, None, True)
            return self._confirm_locked(transaction_id, code, proof)

    def purge_keys(self, password):
        """停用态下凭管理员密码清空全部公钥：零密钥出厂态的唯一安全出口。"""
        if not isinstance(password, str) or not 0 < len(password) <= 256:
            raise Rejected("清空公钥须重新输入管理员密码")
        record = private_json(self.store.directory / "admin.json")
        if not verify_password(record, record.get("username", ""), password):
            raise Rejected("管理员密码无效")
        with self.lock():
            self._expire_locked()
            transaction = self._transaction()
            if transaction and transaction["phase"] in LIVE_PHASES | {"recovery_required"}:
                raise Rejected("已有SSH事务，先确认或恢复，不得清空公钥")
            self._check_sources()
            if self._service_active():
                raise Rejected("SSH 仍在运行，须先停用并确认后再清空公钥")
            state = self._state()
            if state["committed"]["enabled"] or state["effective"]["enabled"]:
                raise Rejected("SSH 配置仍为启用状态，须先停用")
            previous = [key["line"] for key in state["effective"]["keys"]]
            removed = sorted({key["fingerprint"] for key in self._read_keys()} | {key["fingerprint"] for key in state["committed"]["keys"]})
            if not removed:
                return {"ok": True, "fixture": False, "status": "unchanged", "removed": [],
                        "reason": "authorized_keys 已为空，无需清空"}
            state["revision"] += 1
            state["explicit"] = True
            state["committed"]["keys"] = []
            state["effective"]["keys"] = []
            try:
                self._install_host(state, state["committed"], [], "write_purge")
            except (OSError, Rejected):
                try:
                    self._write_keys(previous)
                except (OSError, Rejected):
                    pass
                return {"ok": False, "fixture": False, "restored": False,
                        "reason": "清空公钥写入或回读失败，已尝试恢复原公钥"}
            self.store.remove("ssh-transaction.json")
            return {"ok": True, "fixture": False, "status": "purged", "removed": removed,
                    "public_keys": [], "enabled": False, "revision": state["revision"],
                    "reason": "已清空全部公钥并写入持久停用标记；重启后保持停用。重新启用须先添加公钥并从新 SSH 连接确认"}

    def reconcile_boot(self):
        """开机对账：已提交停用但官方条件仍拉起了 dropbear 时，按已提交状态停止并补写停用标记。"""
        with self.lock():
            self._expire_locked()
            transaction = self._transaction()
            if transaction and transaction["phase"] in LIVE_PHASES | {"recovery_required"}:
                return {"ok": True, "status": "pending", "reason": "SSH事务仍在进行，开机不对账"}
            try:
                state = self._state()
                active = self._service_active()
            except (Rejected, OSError):
                return {"ok": False, "status": "unavailable", "reason": "SSH状态或服务读取失败，开机不对账"}
            if not self._explicit(state):
                return {"ok": True, "status": "unmanaged",
                        "reason": "SSH状态为首次观测推导，未经管理器事务提交；开机不写停用标记，由官方 authorized_keys 条件决定"}
            if state["committed"]["enabled"] or not active:
                stale = self._marker_present() if state["committed"]["enabled"] else not self._marker_present()
                if stale:
                    try:
                        self._sync_marker(state["committed"]["enabled"])
                    except (OSError, Rejected):
                        return {"ok": False, "status": "marker_failed", "reason": "SSH停用标记与已提交状态不一致且修正失败"}
                return {"ok": True, "status": "consistent", "reason": "SSH服务与已提交状态一致"}
            live = {key["fingerprint"] for key in self._read_keys()}
            committed = {key["fingerprint"] for key in state["committed"]["keys"]}
            if live != committed:
                return {"ok": False, "status": "diverged", "reason": "宿主公钥与已提交状态不一致，拒绝自动停止；请人工核对"}
            try:
                state["revision"] += 1
                state["effective"] = copy.deepcopy(state["committed"])
                self._install_host(state, state["committed"], [], "write_reconcile")
            except (OSError, Rejected):
                return {"ok": False, "status": "failed", "reason": "开机停止 dropbear 或写入停用标记失败"}
            return {"ok": True, "status": "stopped", "reason": "已按已提交的停用状态停止 dropbear 并写入持久停用标记"}

    def confirm_from_ssh(self, transaction_id, code, ssh_connection):
        if not isinstance(ssh_connection, str) or len(ssh_connection) > 256:
            raise Rejected("必须从真实新 SSH 连接执行确认")
        parts = ssh_connection.split()
        if len(parts) != 4 or not all(_IP.fullmatch(item) for item in (parts[0], parts[2])):
            raise Rejected("SSH_CONNECTION 环境变量无效")
        try:
            client_port, server_port = int(parts[1]), int(parts[3])
        except ValueError:
            raise Rejected("SSH_CONNECTION 端口无效") from None
        if not 1 <= client_port <= 65535 or not 1 <= server_port <= 65535:
            raise Rejected("SSH_CONNECTION 端口无效")
        with self.lock():
            self._expire_locked()
            transaction = self._transaction()
            if not transaction or transaction["id"] != transaction_id or transaction["phase"] not in {"trial", "final"}:
                raise Rejected("SSH事务不存在或不等待新连接确认")
            text(code, r"[a-f0-9]{32}", 32)
            if not hmac.compare_digest(hashlib.sha256(code.encode()).hexdigest(), transaction["code_hash"]):
                raise Rejected("SSH确认码无效")
            if server_port != DEFAULT_PORT:
                raise Rejected("认证连接端口与当前 SSH 服务不匹配")
            since = transaction.get("phase_started_wall", time.time() - self.TTL) - 1
            since_text = datetime.fromtimestamp(since, timezone.utc).isoformat(timespec="seconds")
            output = _run([JOURNALCTL, "--no-pager", "--output=short-iso",
                           f"--unit={DROPBEAR_UNIT}", "--since=" + since_text])
            now_wall = time.time()
            now_mono = self.clock()
            for line in output.splitlines():
                match = _AUTH_LINE.search(line)
                if not match:
                    continue
                _, fingerprint, client_ip, port = match.groups()
                if (fingerprint not in transaction["expected"] or client_ip != parts[0]
                        or int(port) != client_port):
                    continue
                stamp = line.split(None, 1)[0]
                try:
                    event_wall = datetime.fromisoformat(stamp).timestamp()
                except ValueError:
                    continue
                if event_wall + 1 < transaction.get("phase_started_wall", 0):
                    continue
                started_mono = now_mono - (now_wall - event_wall)
                proof = ConnectionProof("ssh", transaction["boot_id"], transaction["generation"],
                                        hashlib.sha256(line.encode()).hexdigest()[:32],
                                        started_mono, server_port, fingerprint, True)
                return self._confirm_locked(transaction_id, code, proof)
            raise Rejected("未找到本次挑战之后的新公钥认证记录；旧连接不能确认")

    def _rollback(self, transaction, reason):
        if self._source_revision() != transaction["source_revision"]:
            transaction.update(phase="recovery_required", restored=False,
                               reason="CONFIG来源变化，拒绝覆盖外部新内容；需要人工恢复")
            self.store.write("ssh-transaction.json", transaction)
            return {"ok": False, "fixture": False, "restored": False,
                    "transaction": self._view(transaction), "reason": transaction["reason"]}
        try:
            old = copy.deepcopy(transaction["old"])
            old["revision"] = max(old["revision"], self._state()["revision"]) + 1
            self._install_host(old, old["committed"],
                               [DEFAULT_PORT] if old["committed"]["enabled"] else [], "write_restore")
            transaction.update(phase="rolled_back", restored=True, reason=reason, code_hash="")
        except (OSError, Rejected):
            transaction.update(phase="recovery_required", restored=False,
                               reason="SSH回退未能证明完成，需要人工恢复")
        self.store.write("ssh-transaction.json", transaction)
        return {"ok": transaction["restored"], "fixture": False, "restored": transaction["restored"],
                "transaction": self._view(transaction), "reason": transaction["reason"]}

    def rollback(self, transaction_id, confirm):
        with self.lock():
            if confirm is not True:
                raise Rejected("SSH回退须明确确认")
            text(transaction_id, r"[a-f0-9]{32}", 32)
            transaction = self._transaction()
            if not transaction or transaction["id"] != transaction_id:
                raise Rejected("SSH recovery transaction not found")
            if transaction["phase"] == "rolled_back":
                return {"ok": True, "fixture": False, "restored": True,
                        "transaction": self._view(transaction), "reason": transaction.get("reason", "")}
            if transaction["phase"] == "committed":
                raise Rejected("SSH事务已提交，回退须重新预览")
            return self._rollback(transaction, "管理员明确回退SSH事务")

    def expire(self):
        with self.lock():
            self._expire_locked()

    def _expire_locked(self):
        transaction = self._transaction()
        if transaction and transaction["phase"] in LIVE_PHASES:
            if transaction["boot_id"] != self.boot_id or transaction["deadline"] <= self.clock():
                self._rollback(transaction, "SSH事务超时或宿主重启，恢复旧配置")
