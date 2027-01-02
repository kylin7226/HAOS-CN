import asyncio
import json
import os
from pathlib import Path
import pwd
import secrets
import stat
import sys
import time

from .auth import Throttle, private_json, verify_password
from .files import FILE_MUTATIONS, FILE_OPERATIONS
from .metrics import Metrics
from .protocol import MAX_MESSAGE, close_writer, peer_uid, read_message, send_message
from .terminal import TerminalManager, TerminalRefused
from .tasks import Tasks

OPERATIONS = frozenset(("snapshot", "tasks.read", "logs.read", "config.preview", "config.apply", "ha.action", "container.inspect", "container.images", "container.adopt", "container.action", "container.preview", "container.rebuild", "container.rollback", "disk.preview", "disk.clean", "network.status", "network.preview", "network.apply", "network.confirm", "official.versions", "repair.status", "repair.check", "repair.apply", "ssh.apply", "ssh.preview", "ssh.snapshot", "ssh.rollback", "ssh.confirm_disable", "ssh.purge_keys", "ota.status", "ota.check", "ota.install", "ota.url_install", "backups.list", "backups.create", "backups.restore", "backups.remove", "service.action", "host.power", "slots.status", "slots.switch", "diagnostics.read", "manager.credentials", "manager.listener", "metrics.token", "images.list", "images.preview", "images.clean", "journal.status", "journal.preview", "journal.clean", "mirrors.status", "mirrors.preview", "mirrors.apply", "pip.status", "pip.preview", "pip.apply", "pip.rollback", "auth.list", "auth.reset", "core.safe_restart", "store.list", "store.add", "store.remove", "recorder.status", "recorder.preview", "recorder.apply", "time.sync", "netcheck.run", "supervisor.recover", "disk.scan", "disk.prune", "recorder.maintain", "core.upgrade", "supervisor.channels", "supervisor.channel", "health.history", "repair.history", "jobs.status"))

# Synchronous read-only operations of the browser broker contract.
SYNC_OPERATIONS = frozenset(("snapshot", "logs.read", "container.inspect", "container.images", "config.preview", "container.preview", "disk.preview", "disk.scan", "ota.status", "ssh.preview", "backups.list", "diagnostics.read", "slots.status", "network.status", "network.preview", "network.confirm", "images.list", "images.preview", "journal.status", "journal.preview", "mirrors.status", "mirrors.preview", "pip.status", "pip.preview", "auth.list", "store.list", "recorder.status", "recorder.preview", "netcheck.run", "supervisor.channels", "health.history", "repair.history", "jobs.status"))


class Broker:
    def __init__(self, state_dir, client_uid, operations, fixture=False):
        self.state_dir = Path(state_dir)
        self.client_uid = client_uid
        self.operations = operations
        self.fixture = fixture
        self.throttle = Throttle()
        self.auth_lock = asyncio.Lock()
        self.tickets = {}
        self.metrics = Metrics(uid=os.geteuid() if fixture else 0)
        self.server = None
        self.clients = 0
        self.tasks = None
        self.terminals = TerminalManager()
        self.terminal_reaper = None
        self.pip_reconciler = None
        # The broker owns the audit log; operations only receive a bounded reader.
        self.operations.audit_history = self.audit_history

    HEALTH_INTERVAL = 300
    HEALTH_START_DELAY = 30
    HEALTH_SAMPLE_TIMEOUT = 45
    PIP_RECONCILE_INTERVAL = 15
    PIP_RECONCILE_START_DELAY = 5
    PIP_RECONCILE_TIMEOUT = 30

    def credential(self):
        return private_json(self.state_dir / "admin.json")

    async def authenticate(self, params):
        async with self.auth_lock:
            self.throttle.check()
            valid = await asyncio.to_thread(verify_password, self.credential(), params.get("username", ""), params.get("password", ""))
            if not valid:
                self.throttle.failed()
                raise ValueError("用户名或密码无效")
            return {"authenticated": True}

    async def terminal_target(self, target):
        if target == "host":
            return ["/bin/sh", "-l"], "宿主（root）"
        item = await self.operations.dispatch("container.inspect", {"id": target})
        if item.get("ok") is not True:
            raise TerminalRefused("container_missing", "容器不存在或信息不可读")
        if item.get("status") != "running":
            raise TerminalRefused("container_not_running", "容器未运行，请先启动容器")
        if item.get("category") not in ("managed", "independent"):
            raise TerminalRefused("container_unmanaged", "容器身份未经确认，不允许进入终端")
        identity = item.get("id")
        if not isinstance(identity, str) or len(identity) != 64 or any(ch not in "0123456789abcdef" for ch in identity):
            raise TerminalRefused("container_identity", "容器身份无效")
        name = item.get("name")
        title = name if isinstance(name, str) and name else "容器 " + identity[:12]
        return ["/usr/bin/docker", "exec", "-it", identity, "/bin/sh"], title

    def audit(self, operation, success):
        path = self.state_dir / "audit.jsonl"
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError("审计文件权限无效")
            if info.st_size >= 2 * 1024 * 1024:
                os.close(fd)
                fd = -1
                os.replace(path, self.state_dir / "audit.previous.jsonl")
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            os.write(fd, (json.dumps({"time": time.time(), "operation": operation, "success": success}) + "\n").encode())
        finally:
            if fd >= 0:
                os.close(fd)

    def recent_audit(self, limit=50):
        # Bounded read-only tail of the current audit log. Entries already contain
        # only time/operation/success; no secret ever reaches the browser.
        path = self.state_dir / "audit.jsonl"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return []
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or info.st_size > 2 * 1024 * 1024):
                return []
            with os.fdopen(fd, "rb") as stream:
                fd = -1
                stream.seek(max(0, info.st_size - 65536))
                data = stream.read(65536)
        finally:
            if fd >= 0:
                os.close(fd)
        lines = data.decode("utf-8", "replace").splitlines()
        if info.st_size > 65536:
            lines = lines[1:]
        entries = []
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and isinstance(record.get("operation"), str):
                entries.append({"time": record.get("time"), "operation": record["operation"],
                                "status": "success" if record.get("success") is True else "failure",
                                "target": "host", "reason": ""})
        return entries[-limit:]

    def audit_history(self, operations, limit=50):
        """Most recent audit entries of the given operations (bounded read of the current log)."""
        wanted = set(operations)
        path = self.state_dir / "audit.jsonl"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return []
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or info.st_size > 2 * 1024 * 1024):
                return []
            with os.fdopen(fd, "rb") as stream:
                fd = -1
                data = stream.read(2 * 1024 * 1024)
        finally:
            if fd >= 0:
                os.close(fd)
        entries = []
        for line in data.decode("utf-8", "replace").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("operation") in wanted:
                entries.append({"time": record.get("time"), "operation": record["operation"],
                                "status": "success" if record.get("success") is True else "failure"})
        return entries[-limit:]

    async def handle(self, reader, writer):
        if peer_uid(writer.get_extra_info("socket")) != self.client_uid or self.clients >= 12:
            await close_writer(writer)
            return
        self.clients += 1
        operation = ""
        try:
            request = await read_message(reader, timeout=10)
            operation = request.get("operation")
            params = request.get("params", {})
            if not isinstance(operation, str) or not isinstance(params, dict):
                raise ValueError("维护协议参数无效")
            if operation == "bootstrap":
                result = {"initialized": (self.state_dir / "admin.json").is_file()}
            elif operation == "auth.login":
                result = await self.authenticate(params)
                self.audit("auth.login", True)
            elif operation == "terminal.grant":
                if params.get("confirm") is not True:
                    raise TerminalRefused("confirm", "必须明确确认 ROOT 风险")
                owner = params.get("owner")
                if not isinstance(owner, str) or not owner or len(owner) > 128:
                    raise TerminalRefused("owner", "终端身份无效")
                self.tickets = {key: val for key, val in self.tickets.items() if val["expires"] > time.monotonic()}
                if len(self.tickets) >= 8:
                    raise TerminalRefused("limit", "终端授权数量超限，请稍后重试")
                session_id = params.get("session")
                if session_id is not None:
                    if not isinstance(session_id, str) or not session_id or len(session_id) > 64:
                        raise TerminalRefused("session", "终端会话无效")
                    session = self.terminals.get(session_id, owner)
                    if session is None:
                        raise TerminalRefused("session_missing", "终端会话不存在或已结束")
                    if session.closed:
                        raise TerminalRefused("session_closed", session.exit_reason or "会话已结束")
                    target = session.target
                else:
                    target = params.get("target")
                    if not isinstance(target, str) or not target or len(target) > 64:
                        raise TerminalRefused("target", "终端目标无效")
                    # Validate capacity and container state before issuing a ticket so the
                    # browser keeps its current connection when a new session is refused.
                    await self.terminals.ensure_capacity()
                    await self.terminal_target(target)
                ticket = secrets.token_urlsafe(32)
                self.tickets[ticket] = {"target": target, "owner": owner, "session": session_id, "expires": time.monotonic() + 30}
                self.audit("terminal.grant", True)
                result = {"ticket": ticket}
            elif operation == "terminal.open":
                grant = self.tickets.pop(params.get("ticket"), None)
                if not grant or grant["expires"] <= time.monotonic():
                    raise TerminalRefused("ticket", "终端授权已失效，请重新连接")
                owner = grant["owner"]
                session = None
                if grant.get("session"):
                    session = self.terminals.get(grant["session"], owner)
                    if session is None:
                        raise TerminalRefused("session_missing", "终端会话不存在或已结束")
                    if session.closed:
                        raise TerminalRefused("session_closed", session.exit_reason or "会话已结束")
                else:
                    argv, title = await self.terminal_target(grant["target"])
                    session = await self.terminals.create(argv, owner, grant["target"], title)
                self.audit("terminal.open", True)
                await session.attach(reader, writer, owner)
                return
            elif operation == "terminal.list":
                owner = params.get("owner")
                if not isinstance(owner, str) or not owner or len(owner) > 128:
                    raise TerminalRefused("owner", "终端身份无效")
                result = {"sessions": await self.terminals.list(owner)}
            elif operation == "terminal.close":
                owner = params.get("owner")
                if not isinstance(owner, str) or not owner or len(owner) > 128:
                    raise TerminalRefused("owner", "终端身份无效")
                session_id = params.get("session")
                if not isinstance(session_id, str) or not session_id or len(session_id) > 64:
                    raise TerminalRefused("session", "终端会话无效")
                await self.terminals.close(session_id, owner)
                self.audit("terminal.close", True)
                result = {"closed": True}
            elif operation == "terminal.close_owner":
                owner = params.get("owner")
                if not isinstance(owner, str) or not owner or len(owner) > 128:
                    raise TerminalRefused("owner", "终端身份无效")
                await self.terminals.close_owner(owner)
                self.audit("terminal.close", True)
                result = {"closed": True}
            elif operation == "terminal.rename":
                owner = params.get("owner")
                if not isinstance(owner, str) or not owner or len(owner) > 128:
                    raise TerminalRefused("owner", "终端身份无效")
                session_id = params.get("session")
                if not isinstance(session_id, str) or not session_id or len(session_id) > 64:
                    raise TerminalRefused("session", "终端会话无效")
                title = self.terminals.rename(session_id, owner, params.get("title"))
                self.audit("terminal.rename", True)
                result = {"title": title}
            elif operation in {"manager.credentials", "manager.listener", "metrics.token"}:
                result = await asyncio.wait_for(self.operations.dispatch(operation, params), 30)
                # Token verification runs on every public metrics poll; auditing it
                # would fill the audit log with HA poller entries.
                if not (operation == "metrics.token" and params.get("action") == "verify"):
                    self.audit(operation, result.get("ok") is True)
            elif operation == "metrics":
                result = self.metrics.snapshot()
            elif operation == "tasks.read":
                result = self.tasks.get(params.get("id")) if "id" in params else {"tasks": self.tasks.list()}
            elif operation in {"ssh.snapshot", "ssh.preview", "ssh.apply", "ssh.rollback", "ssh.confirm_disable", "ssh.purge_keys"}:
                result = await asyncio.wait_for(self.operations.dispatch(operation, params), 30)
                if operation in {"ssh.apply", "ssh.rollback", "ssh.confirm_disable", "ssh.purge_keys"}:
                    self.audit(operation, result.get("ok") is True)
            elif operation == "slots.switch":
                result = await asyncio.wait_for(self.operations.dispatch(operation, params), 30)
                self.audit(operation, result.get("ok") is True)
            elif operation in FILE_OPERATIONS:
                # Synchronous: the task queue only keeps a generic failure reason,
                # which would hide file conflict/readonly details from the editor.
                result = await asyncio.wait_for(self.operations.dispatch(operation, params), 30)
                if operation in FILE_MUTATIONS and not (
                        operation == "files.upload" and params.get("phase") != "finish"):
                    self.audit(operation, result.get("ok") is True)
            elif operation in OPERATIONS:
                if operation in SYNC_OPERATIONS:
                    result = await asyncio.wait_for(self.operations.dispatch(operation, params), 30)
                    if operation == "snapshot":
                        result = {**result, "tasks": self.tasks.list()}
                        if isinstance(result.get("settings"), dict):
                            result["settings"] = {**result["settings"], "audit": self.recent_audit()}
                else:
                    result = {"task": self.tasks.submit(operation, lambda: self.operations.dispatch(operation, params))}
            else:
                raise ValueError("维护动作不受支持")
            await send_message(writer, {"result": result})
        except (ValueError, OSError, TimeoutError, KeyError, TypeError) as exc:
            if isinstance(operation, str) and (operation == "auth.login" or operation in OPERATIONS or operation in FILE_OPERATIONS or operation.startswith("terminal.")):
                self.audit(operation, False)
            try:
                if isinstance(exc, TerminalRefused):
                    await send_message(writer, {"error": str(exc), "code": exc.code})
                else:
                    await send_message(writer, {"error": "动作被拒绝、超时或服务不可用；请核对参数及宿主日志"})
            except (OSError, ValueError, TimeoutError):
                pass
        finally:
            self.clients -= 1
            await close_writer(writer)

    async def _ssh_guard(self):
        while True:
            try:
                await asyncio.to_thread(self.operations.ssh.expire)
            except (ValueError, OSError, KeyError, TypeError):
                pass
            await asyncio.sleep(5)

    async def _health_loop(self):
        """Periodic health samples for health.history; a failing sample is recorded, never raised."""
        await asyncio.sleep(self.HEALTH_START_DELAY)
        while True:
            try:
                async with asyncio.timeout(self.HEALTH_SAMPLE_TIMEOUT):
                    sample = await self.operations.health_sample(self.metrics.snapshot())
            except Exception as exc:  # Sampling must never stop the broker loop.
                sample = {"time": time.time(), "status": "error", "issues": ["健康采样失败"],
                          "reason": "健康采样失败：" + type(exc).__name__}
            try:
                await asyncio.to_thread(self.operations.record_health, sample)
            except (ValueError, OSError):
                pass
            await asyncio.sleep(self.HEALTH_INTERVAL)

    async def _core_pip_loop(self):
        """Keep the persistent Core pip source applied after container recreation/upgrade."""
        reconcile = getattr(self.operations, "reconcile_core_pip", None)
        if not callable(reconcile):
            return
        await asyncio.sleep(self.PIP_RECONCILE_START_DELAY)
        last_failure = None
        while True:
            try:
                async with asyncio.timeout(self.PIP_RECONCILE_TIMEOUT):
                    await reconcile()
                last_failure = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failure = f"{type(exc).__name__}: {exc}"
                if failure != last_failure:
                    print(f"Core pip 源自动对账失败：{failure}", file=sys.stderr, flush=True)
                    last_failure = failure
            await asyncio.sleep(self.PIP_RECONCILE_INTERVAL)

    async def start(self, path):
        if not self.fixture and os.geteuid() != 0:
            raise ValueError("维护 broker 必须由宿主 root 启动")
        info = os.stat(self.state_dir, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("维护数据目录权限无效")
        try:
            stale = os.lstat(path)
        except FileNotFoundError:
            stale = None
        if stale is not None:
            if not stat.S_ISSOCK(stale.st_mode) or stale.st_uid != os.geteuid():
                raise ValueError("维护 socket 路径被非 socket 或非所有者占用")
            os.unlink(path)
        self.tasks = Tasks(self.state_dir, self.audit, getattr(self.operations, "TASK_BUDGETS", None))
        self.server = await asyncio.start_unix_server(self.handle, path, limit=MAX_MESSAGE + 1)
        os.chmod(path, 0o660)
        os.chown(path, os.geteuid(), pwd.getpwuid(self.client_uid).pw_gid)
        await self.metrics.start()
        await asyncio.to_thread(self.operations.ssh.expire)
        guard = asyncio.create_task(self._ssh_guard())
        health = asyncio.create_task(self._health_loop())
        self.terminal_reaper = asyncio.create_task(self.terminals.reaper())
        self.pip_reconciler = asyncio.create_task(self._core_pip_loop())
        try:
            async with self.server:
                await self.server.serve_forever()
        finally:
            guard.cancel()
            health.cancel()
            self.terminal_reaper.cancel()
            self.pip_reconciler.cancel()
            await asyncio.gather(guard, health, self.terminal_reaper, self.pip_reconciler, return_exceptions=True)
            await self.terminals.close_all()
            await self.metrics.close()
