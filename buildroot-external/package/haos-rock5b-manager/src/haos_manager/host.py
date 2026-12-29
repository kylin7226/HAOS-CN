from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
import re
import secrets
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
                "/sbin/ip", "/usr/bin/openssl", "/usr/bin/rauc", "/usr/bin/timedatectl",
                "/usr/sbin/fw_printenv", "/usr/bin/fw_printenv",
                "/usr/sbin/fw_setenv", "/usr/bin/fw_setenv"}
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

    def remove(self, name: str):
        text(name, r"[a-z][a-z0-9_-]*\.json", 80)
        if self.fixture:
            self.memory.pop(name, None)
            return
        self._check()
        try:
            os.unlink(self.directory / name)
        except FileNotFoundError:
            pass
        directory_fd = os.open(self.directory, os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)


class Host:
    FIELDS = {
        "host": {"hostname", "timezone", "ntp_servers"},
        "network": {"connection", "method", "address", "gateway", "dns"},
        "ssh": {"public_keys", "port"},
        "manager": {"port"},
    }
    REASONS = {
        "host": "主机名、时区和 NTP 写入 /mnt/overlay 持久化文件并回读，失败恢复旧文件",
        "network": "网络 IPv4 请使用网络页的独立接口：预览、执行、120 秒宿主计时回退与新连接确认",
        "ssh": "SSH 公钥与启停请使用 SSH 页的独立事务接口：预览、确认、回读与失败回退",
        "manager": "监听端口与登录凭据请使用管理设置页的独立接口修改；通用配置入口不直接改写监听",
    }
    OVERLAY = {
        "hostname": "/mnt/overlay/etc/hostname",
        "timezone": "/mnt/overlay/etc/localtime",
        "ntp_servers": "/mnt/overlay/etc/systemd/timesyncd.conf.d/20-custom.conf",
        "network": "/mnt/overlay/etc/NetworkManager/system-connections",
        "ssh": "/mnt/overlay/root/.ssh/authorized_keys",
    }

    def __init__(self, fixture: bool = False, overlay: dict | None = None, runtime: bool | None = None):
        self.fixture = fixture
        self.overlay = {key: Path(value) for key, value in (overlay or self.OVERLAY).items()}
        self.runtime = (not fixture and overlay is None) if runtime is None else runtime
        self.revision = 0
        self._rollback = None
        self.settings = {"host": {"hostname": "rock5b", "timezone": "Etc/UTC",
                                  "ntp_servers": ["time.cloudflare.com"]},
                         "network": {"connection": "haos-default", "method": "auto"},
                         "ssh": {"public_keys": [], "port": 22222}, "manager": {"port": 58765}}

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

    def _check_directory(self, path: Path) -> None:
        if not path.is_absolute():
            raise Rejected("overlay path must be absolute")
        current = path.parent
        first = True
        while True:
            try:
                info = current.lstat()
            except OSError as exc:
                raise Rejected("overlay directory unavailable") from exc
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise Rejected("unsafe overlay directory")
            if self.runtime and first and (info.st_uid != 0 or info.st_mode & 0o022):
                raise Rejected("overlay directory must be root owned and not writable by others")
            if current == current.parent:
                return
            current = current.parent
            first = False

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @staticmethod
    def _write_fd(fd: int, data: bytes) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write")
            view = view[written:]
        os.ftruncate(fd, len(data))
        os.fsync(fd)

    def _atomic_write(self, path: Path, data: bytes, mode: int) -> None:
        fd, temporary = tempfile.mkstemp(prefix=".haos-manager-", dir=path.parent)
        try:
            os.fchmod(fd, mode)
            stream = os.fdopen(fd, "wb")
            fd = -1
            with stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            temporary = None
            self._fsync_directory(path.parent)
        finally:
            if fd >= 0:
                os.close(fd)
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass

    def _atomic_symlink(self, path: Path, target: str) -> None:
        temporary = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}"
        try:
            os.symlink(target, temporary)
            os.replace(temporary, path)
            temporary = None
            self._fsync_directory(path.parent)
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass

    def _unlink_if_exists(self, path: Path) -> None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            return
        self._fsync_directory(path.parent)

    def _restore_in_place(self, path: Path, data: bytes) -> None:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Rejected("unsafe hostname overlay file")
            self._write_fd(fd, data)
        finally:
            os.close(fd)

    @staticmethod
    def _render_ntp(old_data: bytes | None, servers: list[str]) -> bytes:
        line = "NTP=" + " ".join(servers) + "\n"
        if old_data is None:
            return ("[Time]\n" + line).encode("utf-8")
        try:
            content = old_data.decode("utf-8")
        except UnicodeError as exc:
            raise Rejected("invalid NTP drop-in encoding") from exc
        output = []
        in_time = False
        replaced = False
        for item in content.splitlines(keepends=True):
            stripped = item.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                in_time = stripped == "[Time]"
                output.append(item)
                continue
            if in_time and re.match(r"^\s*NTP\s*=", item):
                if not replaced:
                    output.append(line)
                    replaced = True
                continue
            output.append(item)
        if not replaced:
            header = next((index for index, item in enumerate(output) if item.strip() == "[Time]"), None)
            if header is None:
                if output and not output[-1].endswith("\n"):
                    output[-1] += "\n"
                output.append("[Time]\n")
                header = len(output) - 1
            output.insert(header + 1, line)
        return "".join(output).encode("utf-8")

    def _restore_ntp(self, path: Path, old_data: bytes | None, old_mode: int | None) -> None:
        if old_data is None:
            self._unlink_if_exists(path)
        else:
            self._atomic_write(path, old_data, old_mode or 0o644)

    def _restore_timezone(self, path: Path, old: tuple) -> None:
        kind, data, mode = old
        if kind == "symlink":
            self._atomic_symlink(path, data)
        elif kind == "file":
            self._atomic_write(path, data, mode)
        else:
            self._unlink_if_exists(path)

    def _apply_hostname(self, value: str):
        path = self.overlay["hostname"]
        self._check_directory(path)
        try:
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        except OSError as exc:
            raise Rejected("hostname overlay file unavailable") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                raise Rejected("unsafe hostname overlay file")
            if self.runtime and (info.st_uid != 0 or info.st_mode & 0o022):
                raise Rejected("hostname overlay file must be root owned and not writable by others")
            os.lseek(fd, 0, os.SEEK_SET)
            old = os.read(fd, 4097)
            if len(old) > 4096:
                raise Rejected("hostname overlay file too large")
            self._write_fd(fd, (value + "\n").encode("ascii"))
        finally:
            os.close(fd)
        old_name = old.decode("utf-8", "ignore").strip()
        if self.runtime:
            try:
                socket.sethostname(value)
            except OSError as exc:
                self._restore_in_place(path, old)
                raise Rejected("hostname runtime update failed; restored hostname file") from exc

        def undo():
            self._restore_in_place(path, old)
            if self.runtime and old_name:
                try:
                    socket.sethostname(old_name)
                except OSError:
                    pass

        return undo, value

    def _apply_timezone(self, value: str):
        path = self.overlay["timezone"]
        self._check_directory(path)
        try:
            zone = (Path("/usr/share/zoneinfo") / value).resolve(strict=True)
        except OSError as exc:
            raise Rejected("timezone data unavailable") from exc
        if not zone.is_file():
            raise Rejected("timezone data unavailable")
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            old = ("absent", None, None)
        else:
            if stat.S_ISLNK(info.st_mode):
                old = ("symlink", os.readlink(path), None)
            elif stat.S_ISREG(info.st_mode):
                if info.st_size > 4096:
                    raise Rejected("timezone overlay file too large")
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    data = os.read(fd, 4097)
                finally:
                    os.close(fd)
                if len(data) > 4096:
                    raise Rejected("timezone overlay file too large")
                old = ("file", data, stat.S_IMODE(info.st_mode))
            else:
                raise Rejected("unsafe timezone overlay target")
        try:
            self._atomic_symlink(path, "/usr/share/zoneinfo/" + value)
        except BaseException:
            self._restore_timezone(path, old)
            raise

        def undo():
            self._restore_timezone(path, old)

        return undo, value

    def _apply_ntp(self, servers: list[str]):
        path = self.overlay["ntp_servers"]
        self._check_directory(path)
        old_data = None
        old_mode = None
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(info.st_mode):
                raise Rejected("unsafe NTP drop-in")
            if self.runtime and (info.st_uid != 0 or info.st_mode & 0o022):
                raise Rejected("NTP drop-in must be root owned and not writable by others")
            if info.st_size > 65536:
                raise Rejected("NTP drop-in too large")
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                old_data = os.read(fd, 65537)
            finally:
                os.close(fd)
            if len(old_data) > 65536:
                raise Rejected("NTP drop-in too large")
            old_mode = stat.S_IMODE(info.st_mode)
        new_data = self._render_ntp(old_data, servers)
        try:
            self._atomic_write(path, new_data, old_mode or 0o644)
        except BaseException:
            self._restore_ntp(path, old_data, old_mode)
            raise

        def undo():
            self._restore_ntp(path, old_data, old_mode)

        return undo, list(servers)

    def _apply_host_key(self, key: str, value):
        if key == "hostname":
            return self._apply_hostname(value)
        if key == "timezone":
            return self._apply_timezone(value)
        return self._apply_ntp(value)

    def _read_hostname_value(self):
        try:
            fd = os.open(self.overlay["hostname"], os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                return None
            raw = os.read(fd, 4097)
        except OSError:
            return None
        finally:
            os.close(fd)
        if len(raw) > 4096:
            return None
        try:
            value = raw.decode("utf-8").strip()
        except UnicodeError:
            return None
        return value or None

    def _read_timezone_value(self):
        try:
            target = os.readlink(self.overlay["timezone"])
        except OSError:
            return None
        prefix = "/usr/share/zoneinfo/"
        if not target.startswith(prefix):
            return None
        value = target[len(prefix):]
        if value.startswith("posix/"):
            value = value[len("posix/"):]
        if not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", value):
            return None
        return value

    def _read_ntp_value(self):
        try:
            fd = os.open(self.overlay["ntp_servers"], os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return []
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                return []
            raw = os.read(fd, 65537)
        except OSError:
            return []
        finally:
            os.close(fd)
        if len(raw) > 65536:
            return []
        try:
            content = raw.decode("utf-8")
        except UnicodeError:
            return []
        servers = []
        in_time = False
        for item in content.splitlines():
            stripped = item.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                in_time = stripped == "[Time]"
                continue
            if in_time:
                key, separator, value = stripped.partition("=")
                if separator and key.strip() == "NTP":
                    servers = value.split()
        return servers

    def _read_host_values(self) -> dict:
        return {"hostname": self._read_hostname_value(), "timezone": self._read_timezone_value(),
                "ntp_servers": self._read_ntp_value()}

    def commit(self) -> None:
        self._rollback = None

    def rollback_last(self) -> bool:
        if self._rollback is None:
            return False
        errors = False
        for undo in reversed(self._rollback):
            try:
                undo()
            except (OSError, Rejected, ValueError):
                errors = True
        self._rollback = None
        if errors:
            raise Rejected("host rollback encountered an error")
        return True

    def preview(self, service: str, changes: dict) -> dict:
        normalized = self.validate(service, changes)
        writable = self.fixture or service == "host"
        reason = "fixture only; no host write" if self.fixture else (
            "写入 overlay 持久化文件并回读；失败恢复旧文件" if service == "host" else self.REASONS[service])
        return {"ok": True, "service": service, "changes": redact(normalized),
                "revision": self.revision, "readonly": not writable, "supported": writable,
                "reason": reason,
                "persistence": {key: str(value) for key, value in self.overlay.items()},
                "requires_new_connection": service != "host"}

    def apply(self, service: str, changes: dict, revision: int) -> dict:
        normalized = self.validate(service, changes)
        if service == "ssh":
            return readonly("SSH修改必须使用独立事务接口，不能通过普通配置绕过确认与回退")
        if not self.fixture and service != "host":
            return readonly(self.REASONS[service])
        integer(revision, 0, 2**53 - 1)
        if revision != self.revision:
            raise Rejected("stale configuration revision")
        if self.revision >= 2**53 - 1:
            raise Rejected("configuration revision exhausted")
        if self.fixture:
            self.settings[service].update(normalized)
            self.revision += 1
            return {"ok": True, "fixture": True, "revision": self.revision,
                    "settings": copy.deepcopy(self.settings[service])}
        if self._rollback is not None:
            raise Rejected("previous host change not committed")
        undo = []
        try:
            for key, value in normalized.items():
                undo_fn, _ = self._apply_host_key(key, value)
                undo.append(undo_fn)
            readback = self._read_host_values()
            if any(readback[key] != value for key, value in normalized.items()):
                raise Rejected("host configuration readback mismatch; restored previous files")
        except BaseException:
            for undo_fn in reversed(undo):
                try:
                    undo_fn()
                except (OSError, Rejected, ValueError):
                    pass
            raise
        self.revision += 1
        self._rollback = undo
        effects = {
            "hostname": f"已写入 {self.overlay['hostname']} 并更新当前内核主机名；未修改 /etc/hosts，常驻服务可能保留旧名",
            "timezone": f"已原子替换 {self.overlay['timezone']} 符号链接；新进程使用新时区，常驻服务可能需重启",
            "ntp_servers": f"已原子写入 {self.overlay['ntp_servers']}；broker 将重启 systemd-timesyncd 并回读",
        }
        return {"ok": True, "fixture": False, "revision": self.revision,
                "persisted": {key: str(self.overlay[key]) for key in normalized},
                "readback": {key: readback[key] for key in normalized},
                "requires_reboot": False,
                "effect": "；".join(effects[key] for key in normalized),
                "restart_services": ["systemd-timesyncd.service"] if "ntp_servers" in normalized else []}

    @staticmethod
    def _serial_params(name: str, active_console: bool) -> dict:
        params = {"baud": None, "format": None, "flow": None, "summary": "未配置",
                  "source": None, "cmdline": None, "dropin": None, "driver": None}
        try:
            target = (Path("/sys/class/tty") / name / "device").resolve(strict=False)
            for part in target.parts:
                if re.fullmatch(r"[0-9a-f]{4,8}\.serial(?::[0-9]+)?(?:\.[0-9]+)?", part):
                    params["driver"] = part
                    break
        except OSError:
            pass
        if not active_console:
            return params
        try:
            with Path("/proc/cmdline").open() as stream:
                for token in stream.read(4096).split():
                    if not token.startswith("console="):
                        continue
                    spec = token.partition("=")[2]
                    device, _, options = spec.partition(",")
                    if Path(device).name == name:
                        params["cmdline"] = spec
                        match = re.fullmatch(r"(\d{4,8})([neo]?)([5678]?)([12]?)([r]?)", options)
                        if match:
                            params["baud"] = int(match.group(1))
                            parity = match.group(2).upper() or "N"
                            data = match.group(3) or "8"
                            stop = match.group(4) or "1"
                            params["format"] = f"{data}{parity}{stop}"
                            if match.group(5):
                                params["flow"] = "硬件流控"
                        break
        except OSError:
            pass
        for base in (Path("/usr/lib/systemd/system"), Path("/etc/systemd/system")):
            directory = base / f"serial-getty@{name}.service.d"
            try:
                if not directory.is_dir():
                    continue
                for conf in sorted(directory.glob("*.conf"))[:16]:
                    with conf.open() as stream:
                        for line in stream.read(8192).splitlines():
                            if line.lstrip().startswith("#"):
                                continue
                            if "ExecStart=" not in line or "agetty" not in line:
                                continue
                            command = line.partition("ExecStart=")[2].strip()
                            baud = re.search(r"(?<![\w-])(\d{4,8})(?![\w-])", command)
                            if baud:
                                params["baud"] = int(baud.group(1))
                            if params["format"] is None:
                                data = "7" if re.search(r"(?:^|\s)-7(?:[\s-]|$)", command) else "8"
                                parity = "E" if re.search(r"(?:^|\s)-e(?:[\s-]|$)", command) else "N"
                                params["format"] = f"{data}{parity}1"
                            if params["flow"] is None:
                                params["flow"] = "无流控"
                            params["dropin"] = f"{conf}: {command}"
                            params["source"] = "内核命令行 + getty 配置"
                            break
                    if params["dropin"]:
                        break
                if params["dropin"]:
                    break
            except OSError:
                pass
        if params["source"] is None and params["cmdline"]:
            params["source"] = "内核命令行"
        if params["format"] is None:
            params["format"] = "8N1"
        if params["flow"] is None:
            params["flow"] = "无流控"
        if params["baud"] is not None:
            params["summary"] = f"{params['baud']} {params['format']} · {params['flow']}"
        return params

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
            active_console = path.name in consoles
            rescue = path.name == "ttyS2" or active_console
            ttys.append({"id": path.name, "device": "/dev/" + path.name,
                         "role": "救援控制台" if rescue else "串口设备",
                         "active_console": active_console,
                         "params": self._serial_params(path.name, active_console),
                         "readonly": True, "reason": "救援串口保持只读" if rescue else "未确认设备占用，禁止网页修改"})
        return {"hostname": socket.gethostname(), "architecture": os.uname().machine,
                "kernel": os.uname().release, "board": board,
                "os": release.get("PRETTY_NAME"), "os_version": release.get("VERSION_ID"),
                "revision": release.get("ROCK5B_REVISION"), "ttys": ttys,
                "fixture": False, "readonly": False, "reason": self.REASONS["host"]}

    def settings_snapshot(self) -> dict:
        descriptors = {}
        effects = {
            "hostname": "写入 overlay 主机名文件并更新当前内核主机名；不修改 /etc/hosts，常驻服务可能保留旧名",
            "timezone": "原子替换 overlay localtime 符号链接；新进程使用新时区，常驻服务可能需重启",
            "ntp_servers": "原子写入 timesyncd drop-in 并重启 systemd-timesyncd；失败恢复旧文件",
        }
        current = copy.deepcopy(self.settings["host"]) if self.fixture else self._read_host_values()
        for key, field in (("host.hostname", "hostname"), ("host.timezone", "timezone"), ("host.ntp", "ntp_servers")):
            descriptors[key] = {"current": current[field],
                                "supported": True, "editable": True, "readonly": False,
                                "persistent": False if self.fixture else str(self.overlay[field]),
                                "effect": "isolated fixture memory" if self.fixture else effects[field],
                                "reason": "fixture only; no host write" if self.fixture else
                                "写入持久化 overlay 文件并回读；失败恢复旧文件"}
        for key, service in (("network.ipv4", "network"), ("network.gateway", "network"), ("network.dns", "network"),
                             ("ssh.enabled", "ssh"), ("ssh.port", "ssh"), ("ssh.public_key", "ssh"),
                             ("manager.listen_address", "manager"), ("manager.listen_port", "manager")):
            descriptors[key] = {"supported": False, "editable": False, "readonly": True,
                                "reason": self.REASONS[service]}
        for key in ("services.manager.log_level", "services.manager.no_proxy", "manager.session_timeout", "manager.log_retention_days"):
            descriptors[key] = {"supported": False, "editable": False, "readonly": True,
                                "reason": "no verified dynamic service consumer; arbitrary environment injection is prohibited"}
        extra = {"fields": descriptors, "log_sources": [
            {"id": key, "name": name} for key, name in (
                ("host", "宿主日志"), ("kernel", "内核"), ("core", "Home Assistant Core"),
                ("supervisor", "Supervisor"), ("docker", "Docker 服务"), ("ssh", "SSH"),
                ("journal", "系统 Journal"), ("manager", "管理器"))]}
        if self.fixture:
            return {"revision": self.revision, **copy.deepcopy(self.settings), **extra}
        return {"revision": self.revision,
                **{key: ({"readonly": False, "reason": self.REASONS["host"]} if key == "host" else
                          {"readonly": True, "reason": self.REASONS[key]}) for key in self.FIELDS},
                "persistence": {key: str(value) for key, value in self.overlay.items()}, **extra}
