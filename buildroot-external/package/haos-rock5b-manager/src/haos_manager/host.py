from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .ssh_keys import parse_public_key


class Rejected(ValueError):
    """Safe error text: never include command output or submitted secrets."""


def fields(params: dict, allowed: set[str], required: set[str] = frozenset()) -> None:
    if type(params) is not dict or set(params) - allowed or not required <= set(params):
        raise Rejected("invalid fields")


def text(value, pattern: str, limit: int = 128) -> str:
    if not isinstance(value, str) or len(value) > limit or not re.fullmatch(pattern, value):
        raise Rejected("invalid value")
    return value


def integer(value, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise Rejected("integer out of range")
    return value


def readonly(reason: str) -> dict:
    return {"ok": False, "readonly": True, "disabled": True, "reason": reason}


_SECRET = re.compile(r'''(?i)((?:access[_-]?token|refresh[_-]?token|authorization|password|secret|api[_-]?key|token)["']?\s*[=:]\s*)(?:"[^"\n]*"|'[^'\n]*'|[^\s,;]+)''')


def redact(value):
    if isinstance(value, dict):
        return {k: ("***" if re.search(r"(?i)token|secret|password|authorization|api.?key|^env$", k)
                    else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)(Bearer|Basic)\s+[^\s\"']+", r"\1 ***", value)
        value = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\1***@", value)
        return _SECRET.sub(r"\1***", value)
    return value


class Runner:
    """Only internal fixed argv, no shell, inherited secrets, proxies or stdin."""
    BINARIES = {"/usr/bin/ha", "/usr/bin/systemctl", "/usr/bin/journalctl", "/usr/sbin/haos-rock5b-update",
                "/sbin/ip", "/usr/bin/openssl", "/usr/bin/rauc"}
    LIMIT = 1024 * 1024

    def __init__(self, fixture: bool = False):
        self.fixture = fixture

    async def run(self, argv: list[str], timeout: float = 15) -> str:
        if self.fixture:
            raise Rejected("fixture cannot execute host commands")
        if (not argv or argv[0] not in self.BINARIES or len(argv) > 24
                or any(not isinstance(a, str) or len(a) > 256 or "\x00" in a for a in argv)
                or sum(map(len, argv)) > 2048 or not 0 < timeout <= 60):
            raise Rejected("command rejected")
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8",
                     "LC_ALL": "C.UTF-8", "HOME": "/root"}, start_new_session=True)
        except OSError as exc:
            raise Rejected("host command unavailable") from exc

        async def read(stream):
            chunks, size = [], 0
            while True:
                chunk = await stream.read(16384)
                if not chunk:
                    return b"".join(chunks)
                size += len(chunk)
                if size > self.LIMIT:
                    raise Rejected("command output limit exceeded")
                chunks.append(chunk)

        tasks = [asyncio.create_task(read(proc.stdout)), asyncio.create_task(read(proc.stderr)),
                 asyncio.create_task(proc.wait())]
        try:
            out, _, code = await asyncio.wait_for(asyncio.gather(*tasks), timeout)
            if code:
                raise Rejected("host command failed")
            return out.decode("utf-8", "replace")
        except BaseException:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.shield(proc.wait())
            raise


class Store:
    """Private root-owned state; fixture is memory-only and never creates files."""
    def __init__(self, directory: Path, fixture: bool = False):
        self.directory = Path(directory)
        self.fixture = fixture
        self.memory: dict = {}

    def _check(self):
        path = self.directory
        if not path.is_absolute():
            raise Rejected("state directory must be absolute")
        for parent in [*reversed(path.parents), path]:
            info = parent.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise Rejected("unsafe state directory")
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise Rejected("state ancestors must be root owned and not writable by others")
        if path.stat().st_mode & 0o077:
            raise Rejected("state directory must be private")

    def read(self, name: str, default=None):
        text(name, r"[a-z][a-z0-9_-]*\.json", 80)
        if self.fixture:
            return copy.deepcopy(self.memory.get(name, default))
        self._check()
        try:
            fd = os.open(self.directory / name, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return copy.deepcopy(default)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or info.st_mode & 0o077 or info.st_size > 1024 * 1024):
                raise Rejected("unsafe state record")
            try:
                return json.loads(handle.read(1024 * 1024 + 1))
            except (ValueError, UnicodeError) as exc:
                raise Rejected("invalid state record") from exc

    def write(self, name: str, value):
        text(name, r"[a-z][a-z0-9_-]*\.json", 80)
        if self.fixture:
            self.memory[name] = copy.deepcopy(value)
            return
        self._check()
        payload = json.dumps(value, sort_keys=True).encode()
        if len(payload) > 1024 * 1024:
            raise Rejected("state record too large")
        fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.directory / name)
            directory_fd = os.open(self.directory, os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


class Host:
    FIELDS = {
        "host": {"hostname", "timezone", "ntp_servers"},
        "network": {"connection", "method", "address", "gateway", "dns"},
        "ssh": {"public_keys", "port"},
        "manager": {"port"},
    }
    REASONS = {
        "host": "已识别 HAOS 持久化位置；尚未验证板端写后回读及恢复，当前只读",
        "network": "尚未实现宿主计时回退和变更后新连接验证，网络修改禁用",
        "ssh": "尚未实现宿主计时回退、CONFIG 公钥冲突及新 SSH 连接验证，端口与公钥修改禁用",
        "manager": "尚未实现监听变更后的新连接验证及宿主回退，监听修改禁用",
    }
    OVERLAY = {
        "hostname": "/mnt/overlay/etc/hostname",
        "timezone": "/mnt/overlay/etc/localtime",
        "ntp_servers": "/mnt/overlay/etc/systemd/timesyncd.conf.d/20-custom.conf",
        "network": "/mnt/overlay/etc/NetworkManager/system-connections",
        "ssh": "/mnt/overlay/root/.ssh/authorized_keys",
    }

    def __init__(self, fixture: bool = False):
        self.fixture = fixture
        self.revision = 0
        self.settings = {"host": {"hostname": "rock5b", "timezone": "Etc/UTC",
                                  "ntp_servers": ["time.cloudflare.com"]},
                         "network": {"connection": "haos-default", "method": "auto"},
                         "ssh": {"public_keys": [], "port": 22222}, "manager": {"port": 8099}}

    def validate(self, service: str, changes: dict) -> dict:
        if service not in self.FIELDS:
            raise Rejected("unsupported configuration service")
        fields(changes, self.FIELDS[service])
        if not changes:
            raise Rejected("empty changes")
        result = copy.deepcopy(changes)
        import ipaddress
        for key, value in result.items():
            if key == "hostname":
                text(value, r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", 63)
            elif key == "timezone":
                text(value, r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", 100)
                try:
                    ZoneInfo(value)
                except ZoneInfoNotFoundError as exc:
                    raise Rejected("unknown timezone") from exc
            elif key in {"ntp_servers", "dns"}:
                if type(value) is not list or not 1 <= len(value) <= 4:
                    raise Rejected("invalid server list")
                for item in value:
                    if key == "ntp_servers":
                        text(item, r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", 253)
                    else:
                        try:
                            ipaddress.ip_address(item)
                        except ValueError as exc:
                            raise Rejected("invalid DNS address") from exc
            elif key in {"address", "gateway"}:
                try:
                    (ipaddress.ip_interface if key == "address" else ipaddress.ip_address)(value)
                except (ValueError, TypeError) as exc:
                    raise Rejected("invalid network address") from exc
            elif key == "connection":
                text(value, r"[A-Za-z0-9][A-Za-z0-9_.-]*", 64)
            elif key == "method":
                if value not in ("auto", "manual"):
                    raise Rejected("unsupported network method")
            elif key == "port":
                integer(value, 1024, 65535)
            elif key == "public_keys":
                if type(value) is not list or not 1 <= len(value) <= 8:
                    raise Rejected("invalid public key list")
                try:
                    keys = [parse_public_key(item) for item in value]
                except ValueError as exc:
                    raise Rejected("malformed or unsupported public key") from exc
                if len({key["fingerprint"] for key in keys}) != len(keys):
                    raise Rejected("duplicate public key fingerprint")
                result[key] = [item["line"] for item in keys]
        if service == "network" and result.get("method") == "manual" and "address" not in result:
            raise Rejected("manual network requires address")
        return result

    def preview(self, service: str, changes: dict) -> dict:
        normalized = self.validate(service, changes)
        return {"ok": True, "service": service, "changes": redact(normalized),
                "revision": self.revision, "readonly": not self.fixture, "supported": self.fixture,
                "reason": "fixture only; no host write" if self.fixture else self.REASONS[service],
                "persistence": self.OVERLAY, "requires_new_connection": service != "host"}

    def apply(self, service: str, changes: dict, revision: int) -> dict:
        normalized = self.validate(service, changes)
        if service == "ssh":
            return readonly("SSH修改必须使用独立事务接口，不能通过普通配置绕过确认与回退")
        if not self.fixture:
            return readonly(self.REASONS[service])
        integer(revision, 0, 2**53 - 1)
        if revision != self.revision:
            raise Rejected("stale configuration revision")
        if self.revision >= 2**53 - 1:
            raise Rejected("configuration revision exhausted")
        self.settings[service].update(normalized)
        self.revision += 1
        return {"ok": True, "fixture": True, "revision": self.revision,
                "settings": copy.deepcopy(self.settings[service])}

    def snapshot(self) -> dict:
        if self.fixture:
            return {"hostname": self.settings["host"]["hostname"], "architecture": "aarch64",
                    "board": "Radxa Rock 5B (fixture)", "os_version": "18.5.0.2",
                    "os": "Home Assistant OS 18.5.0.2", "fixture": True}
        release = {}
        try:
            with Path("/etc/os-release").open() as stream:
                raw = stream.read(8193)
            if len(raw) <= 8192:
                for line in raw.splitlines():
                    key, separator, value = line.partition("=")
                    if separator and key in {"PRETTY_NAME", "VERSION_ID", "ROCK5B_REVISION"}:
                        release[key] = value.strip('"')
        except OSError:
            pass
        try:
            with Path("/sys/firmware/devicetree/base/model").open() as stream:
                board = stream.read(256).strip("\x00\n")
        except OSError:
            board = None
        consoles = set()
        try:
            with Path("/sys/class/tty/console/active").open() as stream:
                consoles.update(stream.read(1024).split())
        except OSError:
            pass
        ttys = []
        for path in sorted(Path("/sys/class/tty").glob("*"))[:256]:
            if not re.fullmatch(r"tty(?:S|USB|ACM)[0-9]{1,3}", path.name):
                continue
            rescue = path.name == "ttyS2" or path.name in consoles
            ttys.append({"id": path.name, "device": "/dev/" + path.name,
                         "role": "救援控制台" if rescue else "串口设备",
                         "readonly": True, "reason": "救援串口保持只读" if rescue else "未确认设备占用，禁止网页修改"})
        return {"hostname": socket.gethostname(), "architecture": os.uname().machine,
                "kernel": os.uname().release, "board": board,
                "os": release.get("PRETTY_NAME"), "os_version": release.get("VERSION_ID"),
                "revision": release.get("ROCK5B_REVISION"), "ttys": ttys,
                "fixture": False, "readonly": True, "reason": self.REASONS["host"]}

    def settings_snapshot(self) -> dict:
        descriptors = {}
        for key, field in (("host.hostname", "hostname"), ("host.timezone", "timezone"), ("host.ntp", "ntp_servers")):
            descriptors[key] = {"current": copy.deepcopy(self.settings["host"][field]) if self.fixture else None,
                                "supported": self.fixture, "editable": self.fixture, "readonly": not self.fixture,
                                "persistent": False if self.fixture else self.OVERLAY[field],
                                "effect": "isolated fixture memory" if self.fixture else "disabled",
                                "reason": "fixture only; no host write" if self.fixture else self.REASONS["host"]}
        for key, service in (("network.ipv4", "network"), ("network.gateway", "network"), ("network.dns", "network"),
                             ("ssh.enabled", "ssh"), ("ssh.port", "ssh"), ("ssh.public_key", "ssh"),
                             ("manager.listen_address", "manager"), ("manager.listen_port", "manager")):
            descriptors[key] = {"supported": False, "editable": False, "readonly": True,
                                "reason": self.REASONS[service]}
        for key in ("services.manager.log_level", "services.manager.no_proxy", "manager.session_timeout", "manager.log_retention_days"):
            descriptors[key] = {"supported": False, "editable": False, "readonly": True,
                                "reason": "no verified dynamic service consumer; arbitrary environment injection is prohibited"}
        extra = {"fields": descriptors, "log_sources": [{"id": key, "name": key} for key in ("host", "kernel", "core", "supervisor", "docker", "ssh")]}
        if self.fixture:
            return {"revision": self.revision, **copy.deepcopy(self.settings), **extra}
        return {"revision": None, **{key: {"readonly": True, "reason": self.REASONS[key]}
                                    for key in self.FIELDS}, "persistence": self.OVERLAY, **extra}
