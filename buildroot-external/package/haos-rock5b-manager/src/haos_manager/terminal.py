import asyncio
import codecs
import errno
import fcntl
import os
import pty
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


class Terminal:
    active = 0
    REAP_SECONDS = 5

    def __init__(self, argv):
        self.argv = argv
        self.pid = None
        self.fd = None
        self.flowing = asyncio.Event()

    async def run(self, reader, writer):
        if Terminal.active >= 2:
            raise ValueError("终端会话数量已达上限")
        Terminal.active += 1
        try:
            self.pid, self.fd = pty.fork()
            if self.pid == 0:
                try:
                    os.execve(self.argv[0], self.argv, {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "TERM": "xterm-256color", "HOME": "/root", "LANG": "C.UTF-8"})
                except OSError:
                    os._exit(127)
            os.set_blocking(self.fd, False)
            self.flowing.set()
            await send_message(writer, {"type": "ready"})
            output = asyncio.create_task(self.output(writer))
            inputs = asyncio.create_task(self.inputs(reader, writer))
            try:
                done, pending = await asyncio.wait((output, inputs), return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                output.cancel()
                inputs.cancel()
                await asyncio.gather(output, inputs, return_exceptions=True)
        finally:
            await self.close()
            Terminal.active -= 1

    async def output(self, writer):
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        loop = asyncio.get_running_loop()
        while True:
            # 暂停期间不读 PTY，让输出停留在内核缓冲；浏览器恢复后从暂停处继续。
            await self.flowing.wait()
            ready = loop.create_future()
            loop.add_reader(self.fd, lambda: None if ready.done() else ready.set_result(None))
            try:
                await ready
                try:
                    data = os.read(self.fd, 8192)
                except OSError as error:
                    if error.errno == errno.EIO:
                        break
                    raise
                if not data:
                    break
                await send_message(writer, {"type": "output", "data": decoder.decode(data)})
            finally:
                loop.remove_reader(self.fd)
        tail = decoder.decode(b"", final=True)
        if tail:
            await send_message(writer, {"type": "output", "data": tail})
        await send_message(writer, {"type": "closed", "reason": "进程已退出；脱离会话的作业不保证终止"})

    async def inputs(self, reader, writer):
        window, amount = time.monotonic(), 0
        while True:
            message = await read_message(reader, timeout=900)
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
                    try:
                        count = os.write(self.fd, data)
                        data = data[count:]
                    except BlockingIOError:
                        loop = asyncio.get_running_loop()
                        ready = loop.create_future()
                        loop.add_writer(self.fd, lambda: None if ready.done() else ready.set_result(None))
                        try:
                            await asyncio.wait_for(ready, 5)
                        finally:
                            loop.remove_writer(self.fd)
            elif kind == "resize":
                rows, cols = message.get("rows"), message.get("cols")
                if type(rows) is not int or type(cols) is not int or not 2 <= rows <= 300 or not 2 <= cols <= 500:
                    raise ValueError("终端尺寸无效")
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            elif kind == "signal":
                number = {"INT": signal.SIGINT, "TERM": signal.SIGTERM}.get(message.get("signal"))
                if number is None:
                    raise ValueError("终端信号不受支持")
                group = os.tcgetpgrp(self.fd)
                os.killpg(group, number)
            elif kind == "ping":
                await send_message(writer, {"type": "pong"})
            elif kind in ("pause", "resume"):
                # 浏览器接收缓慢时由网页服务暂停/恢复读取，避免慢客户端触发断开。
                if kind == "pause":
                    self.flowing.clear()
                else:
                    self.flowing.set()
            else:
                raise ValueError("终端协议无效")

    async def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.pid:
            try:
                os.killpg(self.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
            for _ in range(20):
                if os.waitpid(self.pid, os.WNOHANG)[0]:
                    self.pid = None
                    return
                await asyncio.sleep(0.05)
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            # SIGKILL 后仍不可中断的进程不再阻塞会话计数；僵尸由 broker 退出时回收。
            deadline = time.monotonic() + self.REAP_SECONDS
            while time.monotonic() < deadline:
                if os.waitpid(self.pid, os.WNOHANG)[0]:
                    break
                await asyncio.sleep(0.1)
            self.pid = None
