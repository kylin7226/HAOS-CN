import asyncio
import codecs
import errno
import fcntl
import os
import pty
import secrets
import signal
import struct
import termios
import time

from .protocol import read_message, send_message


class TerminalRefused(ValueError):
    """Fixed operator-facing reason for a refused terminal; never carries tool output."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class _Subscriber:
    def __init__(self):
        self.items = []
        self.chars = 0
        self.event = asyncio.Event()
        self.closed = False
        self.overflow = False

    def push(self, message):
        if self.closed or self.overflow:
            return
        self.items.append(message)
        if message.get("type") == "output":
            self.chars += len(message.get("data", ""))
        if len(self.items) > 512 or self.chars > 1024 * 1024:
            self.overflow = True
            self.items.clear()
            self.chars = 0
        self.event.set()

    async def pop(self):
        while not self.items and not self.closed and not self.overflow:
            self.event.clear()
            await self.event.wait()
        if self.overflow:
            raise TerminalRefused("slow", "终端输出积压超过上限，已暂停当前窗口；会话仍在后台保留")
        if not self.items:
            return None
        message = self.items.pop(0)
        if message.get("type") == "output":
            self.chars -= len(message.get("data", ""))
        return message

    def wake(self):
        self.closed = True
        self.event.set()


class TerminalSession:
    MAX_BUFFER = 200_000
    REAP_SECONDS = 5

    def __init__(self, argv, owner, target, title):
        self.id = secrets.token_urlsafe(12)
        self.argv = argv
        self.owner = owner
        self.target = target
        self.title = title or target
        self.created = time.time()
        self.last_activity = self.created
        self.pid = None
        self.fd = None
        self.buffer = ""
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.subscribers = set()
        self.output_task = None
        self.closed = False
        self.exit_reason = ""
        self._closed_sent = False
        self._closing = False
        self._close_event = asyncio.Event()
        self._close_done = False

    async def start(self):
        pid, fd = pty.fork()
        if pid == 0:
            env = {
                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                "TERM": "xterm-256color",
                "HOME": "/root",
                "USER": "root",
                "LOGNAME": "root",
                "SHELL": "/bin/sh",
                "PWD": "/root",
                "LANG": "C.UTF-8",
                "COLORTERM": "truecolor",
            }
            try:
                try:
                    os.chdir("/root")
                except OSError:
                    pass
                os.execve(self.argv[0], self.argv, env)
            except OSError:
                os._exit(127)
        self.pid, self.fd = pid, fd
        os.set_blocking(self.fd, False)
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        except OSError:
            pass
        self.output_task = asyncio.create_task(self._output_loop())

    def _broadcast(self, message):
        if message.get("type") == "output":
            self.buffer += message.get("data", "")
            if len(self.buffer) > self.MAX_BUFFER:
                self.buffer = self.buffer[-self.MAX_BUFFER:]
        for subscriber in list(self.subscribers):
            subscriber.push(message)

    def _finish(self, reason):
        if not self.exit_reason:
            self.exit_reason = reason
        self.closed = True
        if self._closed_sent:
            return
        self._closed_sent = True
        self._broadcast({"type": "closed", "reason": self.exit_reason})

    async def _output_loop(self):
        loop = asyncio.get_running_loop()
        try:
            while not self.closed and self.fd is not None:
                ready = loop.create_future()
                fd = self.fd
                loop.add_reader(fd, lambda: None if ready.done() else ready.set_result(None))
                try:
                    await ready
                    try:
                        data = os.read(fd, 8192)
                    except OSError as error:
                        if error.errno == errno.EIO:
                            break
                        raise
                    if not data:
                        break
                    text = self.decoder.decode(data)
                    if text:
                        self.last_activity = time.time()
                        self._broadcast({"type": "output", "data": text})
                finally:
                    loop.remove_reader(fd)
        except asyncio.CancelledError:
            pass
        except OSError:
            if not self.exit_reason:
                self.exit_reason = "终端读取失败，会话已结束"
        finally:
            tail = self.decoder.decode(b"", final=True)
            if tail:
                self._broadcast({"type": "output", "data": tail})
            self._finish(self.exit_reason or "进程已退出，会话已结束")

    async def _send_loop(self, subscriber, writer):
        while True:
            message = await subscriber.pop()
            if message is None:
                return
            await send_message(writer, message)
            if message.get("type") == "closed":
                return

    async def _input_loop(self, reader, subscriber):
        window, amount = time.monotonic(), 0
        while True:
            try:
                message = await read_message(reader, timeout=900)
            except (ValueError, TimeoutError, OSError):
                return
            kind = message.get("type")
            if kind == "input":
                value = message.get("data")
                if not isinstance(value, str) or len(value.encode()) > 8192:
                    raise ValueError("终端输入超限")
                now = time.monotonic()
                if now - window >= 1:
                    window, amount = now, 0
                amount += len(value.encode())
                if amount > 32768:
                    raise ValueError("终端输入速率超限")
                data = value.encode()
                while data:
                    if self.fd is None:
                        return
                    try:
                        count = os.write(self.fd, data)
                        data = data[count:]
                        self.last_activity = time.time()
                    except BlockingIOError:
                        loop = asyncio.get_running_loop()
                        ready = loop.create_future()
                        loop.add_writer(self.fd, lambda: None if ready.done() else ready.set_result(None))
                        try:
                            await asyncio.wait_for(ready, 5)
                        finally:
                            loop.remove_writer(self.fd)
                    except OSError:
                        return
            elif kind == "resize":
                rows, cols = message.get("rows"), message.get("cols")
                if type(rows) is not int or type(cols) is not int or not 2 <= rows <= 300 or not 2 <= cols <= 500:
                    raise ValueError("终端尺寸无效")
                if self.fd is not None:
                    try:
                        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                    except OSError:
                        return
                self.last_activity = time.time()
            elif kind == "signal":
                number = {"INT": signal.SIGINT, "TERM": signal.SIGTERM}.get(message.get("signal"))
                if number is None:
                    raise ValueError("终端信号不受支持")
                if self.fd is None:
                    return
                try:
                    group = os.tcgetpgrp(self.fd)
                    os.killpg(group, number)
                except (OSError, ProcessLookupError):
                    return
                self.last_activity = time.time()
            elif kind == "ping":
                subscriber.push({"type": "pong"})
            elif kind == "close":
                await self.close("用户关闭会话")
                return
            elif kind == "detach":
                return
            else:
                raise ValueError("终端协议无效")

    async def attach(self, reader, writer, owner):
        if owner != self.owner:
            raise TerminalRefused("session", "终端会话不存在或无权访问")
        if self.closed:
            raise TerminalRefused("session_closed", self.exit_reason or "会话已结束")
        subscriber = _Subscriber()
        replay = self.buffer
        self.subscribers.add(subscriber)
        self.last_activity = time.time()
        try:
            await send_message(writer, {
                "type": "ready", "session": self.id, "target": self.target,
                "title": self.title, "created": self.created, "attached": len(self.subscribers),
            })
            for index in range(0, len(replay), 32768):
                await send_message(writer, {"type": "output", "data": replay[index:index + 32768]})
            sender = asyncio.create_task(self._send_loop(subscriber, writer))
            receiver = asyncio.create_task(self._input_loop(reader, subscriber))
            tasks = {sender, receiver}
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            failure = None
            for task in done:
                if not task.cancelled():
                    error = task.exception()
                    if error is not None and failure is None:
                        failure = error
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            if failure is not None:
                raise failure
        finally:
            self.subscribers.discard(subscriber)
            self.last_activity = time.time()

    async def close(self, reason="用户关闭会话"):
        if self._close_done:
            return
        if self._closing:
            await self._close_event.wait()
            return
        self._closing = True
        self.closed = True
        if not self.exit_reason:
            self.exit_reason = reason
        task = self.output_task
        if task is not None and not task.done():
            task.cancel()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        self._finish(self.exit_reason)
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        if self.pid:
            try:
                os.killpg(self.pid, signal.SIGHUP)
            except (ProcessLookupError, PermissionError):
                pass
            for _ in range(20):
                try:
                    waited, _ = os.waitpid(self.pid, os.WNOHANG)
                except ChildProcessError:
                    waited = self.pid
                if waited:
                    self.pid = None
                    break
                await asyncio.sleep(0.05)
            if self.pid:
                try:
                    os.killpg(self.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                deadline = time.monotonic() + self.REAP_SECONDS
                while time.monotonic() < deadline:
                    try:
                        waited, _ = os.waitpid(self.pid, os.WNOHANG)
                    except ChildProcessError:
                        waited = self.pid
                    if waited:
                        break
                    await asyncio.sleep(0.1)
                self.pid = None
        self._closing = False
        self._close_done = True
        self._close_event.set()

    def summary(self):
        return {
            "id": self.id, "target": self.target, "title": self.title,
            "created": self.created, "last_activity": self.last_activity,
            "attached": len(self.subscribers), "alive": not self.closed,
        }


class TerminalManager:
    MAX_SESSIONS = 2
    IDLE_SECONDS = 30 * 60
    REAP_INTERVAL = 30

    def __init__(self):
        self.sessions = {}

    async def expire(self):
        now = time.time()
        for identity, session in list(self.sessions.items()):
            if session.closed and not session.subscribers:
                await session.close(session.exit_reason or "进程已退出，会话已结束")
                self.sessions.pop(identity, None)
            elif not session.closed and not session.subscribers and now - session.last_activity >= self.IDLE_SECONDS:
                await session.close("会话空闲超时，已自动关闭")
                self.sessions.pop(identity, None)

    async def reaper(self):
        while True:
            await asyncio.sleep(self.REAP_INTERVAL)
            try:
                await self.expire()
            except (OSError, ValueError, KeyError, TypeError):
                pass

    async def ensure_capacity(self):
        await self.expire()
        if sum(1 for session in self.sessions.values() if not session.closed) >= self.MAX_SESSIONS:
            raise TerminalRefused("limit", "终端会话数量已达上限（最多 2 个），请先关闭已有会话")

    async def create(self, argv, owner, target, title=None):
        await self.ensure_capacity()
        session = TerminalSession(argv, owner, target, title or target)
        self.sessions[session.id] = session
        try:
            await session.start()
        except BaseException:
            self.sessions.pop(session.id, None)
            await session.close("终端启动失败")
            raise
        return session

    def get(self, identity, owner):
        session = self.sessions.get(identity)
        if session is None or session.owner != owner:
            return None
        return session

    async def list(self, owner):
        await self.expire()
        return [session.summary() for session in sorted(
            self.sessions.values(), key=lambda item: item.created) if session.owner == owner]

    async def close(self, identity, owner):
        session = self.get(identity, owner)
        if session is None:
            raise TerminalRefused("session_missing", "终端会话不存在或已结束")
        await session.close("用户关闭会话")
        self.sessions.pop(identity, None)
        return True

    async def close_owner(self, owner):
        for identity, session in list(self.sessions.items()):
            if session.owner == owner:
                await session.close("登录会话已结束")
                self.sessions.pop(identity, None)

    def rename(self, identity, owner, title):
        session = self.get(identity, owner)
        if session is None or session.closed:
            raise TerminalRefused("session_missing", "终端会话不存在或已结束")
        if not isinstance(title, str):
            raise TerminalRefused("title", "会话名称无效")
        title = title.strip()
        if not 1 <= len(title) <= 40 or any(ord(ch) < 32 or ord(ch) == 127 for ch in title):
            raise TerminalRefused("title", "会话名称必须为 1–40 个可见字符")
        session.title = title
        return title

    async def close_all(self):
        for identity, session in list(self.sessions.items()):
            await session.close("维护服务停止")
            self.sessions.pop(identity, None)


class Terminal:
    active = 0
    REAP_SECONDS = 5

    def __init__(self, argv):
        self.argv = argv

    async def run(self, reader, writer):
        if Terminal.active >= TerminalManager.MAX_SESSIONS:
            raise TerminalRefused("limit", "终端会话数量已达上限（最多 2 个），请先关闭已有会话")
        Terminal.active += 1
        manager = TerminalManager()
        session = None
        try:
            session = await manager.create(self.argv, "local", "host", "local")
            await session.attach(reader, writer, "local")
        finally:
            if session is not None:
                try:
                    await manager.close(session.id, "local")
                except TerminalRefused:
                    pass
            await manager.close_all()
            Terminal.active -= 1
