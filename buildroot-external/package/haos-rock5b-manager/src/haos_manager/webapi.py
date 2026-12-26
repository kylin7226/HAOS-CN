import asyncio
import base64
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import socket
import time
from urllib.parse import urlsplit

from .auth import Sessions
from .broker import OPERATIONS
from .protocol import connect, read_message, rpc, send_message
from .terminal import TerminalRefused

COOKIE = "haos_manager_session"
FILE_BODY_LIMIT = 512 * 1024
TERMINAL_PARK_SECONDS = 60
TERMINAL_RESUME_WAIT_SECONDS = 10
TERMINAL_KEEPALIVE_SECONDS = 30
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'{ws}; "
       "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}


class AuthenticationRequired(ValueError):
    pass


class WebAPI:
    def __init__(self, config, broker_path="/run/haos-manager/broker.sock"):
        self.config = config
        self.broker_path = broker_path
        self.sessions = Sessions()
        self.terminal_grants = {}
        self.terminal_parked = {}
        self.sockets = {}
        self.file_uploads = {}
        self.assets = Path("/usr/share/haos-manager")

    async def call(self, operation, params=None):
        return await rpc(self.broker_path, operation, params)

    def content_security_policy(self, request):
        # Only some browsers let 'self' cover ws: on the same host, so the WebSocket origin is spelled out.
        try:
            host = self.request_origin(request)[len("http://"):]
        except (ValueError, AttributeError):
            host = ""
        return CSP.format(ws=f" ws://{host}" if re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host) else "")

    def request_origin(self, request):
        host = request.host
        if not isinstance(host, str) or not host or any(ch.isspace() for ch in host):
            raise ValueError("Host 无效")
        try:
            parsed = urlsplit("http://" + host)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Host 无效") from exc
        if parsed.hostname is None or port != self.config["port"] or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            raise ValueError("Host 端口不匹配")
        return "http://" + host

    def check_request(self, request):
        if request.scheme != "http":
            raise ValueError("仅允许 HTTP")
        expected = self.request_origin(request)
        origin = request.headers.get("Origin")
        if origin is not None and origin != expected:
            raise ValueError("Origin 不匹配")
        if request.method != "GET" and origin != expected:
            raise ValueError("缺少同源授权")

    def session(self, request, csrf=False):
        token = request.cookies.get(COOKIE)
        entry = self.sessions.get(token)
        if not entry:
            raise AuthenticationRequired("会话无效，请重新登录")
        if csrf and not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), entry["csrf"]):
            raise ValueError("CSRF 校验失败")
        return token, entry

    async def body(self, request):
        if request.content_type != "application/json":
            raise ValueError("请求必须为 JSON")
        value = await request.json()
        if not isinstance(value, dict):
            raise ValueError("请求参数必须为对象")
        return value

    async def bootstrap(self, request):
        from aiohttp import web
        result = await self.call("bootstrap")
        entry = self.sessions.get(request.cookies.get(COOKIE))
        return web.json_response({**result, "demo": False, "authenticated": bool(entry), **({"csrf": entry["csrf"]} if entry else {})})

    async def login(self, request):
        from aiohttp import web
        data = await self.body(request)
        await self.call("auth.login", data)
        old = request.cookies.get(COOKIE)
        await self.revoke(old)
        token, entry = self.sessions.create()
        response = web.json_response({"csrf": entry["csrf"]})
        response.set_cookie(COOKIE, token, secure=False, httponly=True, samesite="Strict", path="/", max_age=self.sessions.absolute)
        return response

    async def revoke(self, token):
        self.sessions.revoke(token)
        for ticket, grant in list(self.terminal_grants.items()):
            if grant["session"] == token:
                del self.terminal_grants[ticket]
        for ticket, parked in list(self.terminal_parked.items()):
            if parked["session"] == token:
                await self._drop_parked(ticket)
        for ws in list(self.sockets.get(token, ())):
            await ws.close(code=1008, message=b"session revoked")

    async def _drop_parked(self, ticket):
        parked = self.terminal_parked.pop(ticket, None)
        if not parked:
            return
        parked["state"] = "closed"
        if parked["expiry"]:
            parked["expiry"].cancel()
        if parked["writer"]:
            parked["writer"].close()
            try:
                await parked["writer"].wait_closed()
            except OSError:
                pass

    async def _park_terminal(self, ticket):
        entry = self.terminal_parked.get(ticket)
        if not entry:
            return False

        async def expire():
            await asyncio.sleep(TERMINAL_PARK_SECONDS)
            await self._drop_parked(ticket)

        try:
            await send_message(entry["writer"], {"type": "pause"})
        except (OSError, ValueError, TimeoutError):
            await self._drop_parked(ticket)
            return False
        # 先发 pause 再登记 parked，保证接回方发送 resume 一定排在 pause 之后。
        entry["state"] = "parked"
        entry["expiry"] = asyncio.create_task(expire())
        return True

    async def revoke_all(self):
        for token in list(self.sessions.entries):
            await self.revoke(token)

    async def logout(self, request):
        from aiohttp import web
        token, _ = self.session(request, csrf=True)
        await self.revoke(token)
        response = web.json_response({"success": True})
        response.del_cookie(COOKIE, path="/")
        return response

    async def state(self, request):
        from aiohttp import web
        self.session(request)
        return web.json_response(await self.call("snapshot"))

    async def metrics(self, request):
        from aiohttp import web
        self.session(request)
        return web.json_response(await self.call("metrics"))

    async def action(self, request):
        from aiohttp import web
        self.session(request, csrf=True)
        data = await self.body(request)
        operation, params = data.get("operation"), data.get("params", {})
        if operation not in OPERATIONS or operation == "snapshot" or operation.startswith("manager.") or not isinstance(params, dict):
            raise ValueError("动作不受支持")
        return web.json_response({"result": await self.call(operation, params)})

    async def read_json(self, request, limit):
        # File payloads exceed the global 64 KiB client_max_size, so they are
        # streamed with an explicit per-route cap instead of request.json().
        if request.content_type != "application/json":
            raise ValueError("请求必须为 JSON")
        length = request.content_length
        if length is not None and length > limit:
            raise ValueError("请求体超过限额")
        chunks, size = [], 0
        async for chunk in request.content.iter_chunked(65536):
            size += len(chunk)
            if size > limit:
                raise ValueError("请求体超过限额")
            chunks.append(chunk)
        try:
            value = json.loads(b"".join(chunks))
        except (ValueError, UnicodeError) as exc:
            raise ValueError("请求 JSON 无效") from exc
        if not isinstance(value, dict):
            raise ValueError("请求参数必须为对象")
        return value

    async def manager_credentials(self, request):
        from aiohttp import web
        self.session(request, csrf=True)
        data = await self.body(request)
        result = await self.call("manager.credentials", data)
        if result.get("ok") is not True:
            return web.json_response({"result": result})
        await self.revoke_all()
        response = web.json_response({"result": result})
        response.del_cookie(COOKIE, path="/")
        return response

    async def manager_listener(self, request):
        from aiohttp import web
        self.session(request, csrf=True)
        data = await self.body(request)
        result = await self.call("manager.listener", data)
        return web.json_response({"result": result})

    async def file_roots(self, request):
        from aiohttp import web
        self.session(request)
        return web.json_response({"result": await self.call("files.roots", {})})

    def _file_handler(self, operation):
        async def handler(request):
            from aiohttp import web
            self.session(request, csrf=True)
            data = await self.read_json(request, FILE_BODY_LIMIT)
            return web.json_response({"result": await self.call(operation, data)})
        return handler

    async def file_upload(self, request):
        from aiohttp import web
        token, _ = self.session(request, csrf=True)
        data = await self.read_json(request, FILE_BODY_LIMIT)
        now = time.monotonic()
        self.file_uploads = {key: expires for key, expires in self.file_uploads.items()
                             if expires > now and self.sessions.get(key, touch=False)}
        phase = data.get("phase")
        if phase == "begin" and token in self.file_uploads:
            raise ValueError("每个会话同时只能进行一个上传")
        result = await self.call("files.upload", data)
        if phase == "begin" and result.get("ok") is True:
            self.file_uploads[token] = now + 130
        elif phase in ("finish", "abort"):
            self.file_uploads.pop(token, None)
        return web.json_response({"result": result})

    async def file_download(self, request):
        from aiohttp import web
        token, _ = self.session(request, csrf=True)
        data = await self.read_json(request, FILE_BODY_LIMIT)
        root, path = data.get("root"), data.get("path")
        first = await self.call("files.download", {"root": root, "path": path})
        if first.get("ok") is not True:
            return web.json_response({"result": first})
        identity, size = first["identity"], first["size"]
        name = path.rsplit("/", 1)[-1] if isinstance(path, str) else ""
        name = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "_" for ch in name) or "download"
        response = web.StreamResponse(headers={
            "Content-Type": "application/octet-stream",
            "Content-Disposition": f'attachment; filename="{name}"',
            "Content-Length": str(size),
            "Content-Security-Policy": CSP.format(ws=""),
            **SECURITY_HEADERS,
        })
        await response.prepare(request)
        # Headers are already sent; a mid-stream failure can only truncate the
        # body. Content-Length then lets the client detect the incomplete file.
        try:
            chunk = base64.b64decode(first["data"])
            await response.write(chunk)
            offset = len(chunk)
            while offset < size:
                if not self.sessions.get(token, touch=False):
                    break
                result = await self.call("files.download",
                                         {"root": root, "path": path, "offset": offset, "identity": identity})
                if result.get("ok") is not True:
                    break
                chunk = base64.b64decode(result["data"])
                if not chunk:
                    break
                await response.write(chunk)
                offset += len(chunk)
                if result.get("eof"):
                    break
        except (ValueError, OSError, TimeoutError, KeyError, TypeError):
            pass
        finally:
            await response.write_eof()
        return response

    async def terminal_grant(self, request):
        from aiohttp import web
        token, _ = self.session(request, csrf=True)
        data = await self.body(request)
        self.terminal_grants = {key: value for key, value in self.terminal_grants.items() if value["expires"] > time.monotonic() and self.sessions.get(value["session"], touch=False)}
        if len(self.terminal_grants) >= 8:
            raise ValueError("终端授权数量超限")
        # Reserve the local one-time ticket first; if the broker grant fails the
        # local ticket is rolled back so no half-issued authorization survives.
        ticket = self.sessions.grant(token, data.get("target"))
        try:
            result = await self.call("terminal.grant", {"target": data.get("target"), "confirm": True})
        except BaseException:
            self.sessions.tickets.pop(ticket, None)
            raise
        self.terminal_grants[ticket] = {"session": token, "broker": result["ticket"], "expires": time.monotonic() + 30}
        return web.json_response({"ticket": ticket})

    async def terminal(self, request):
        from aiohttp import web, WSMsgType
        if request.headers.get("Origin") != self.request_origin(request) or request.query_string:
            raise ValueError("终端必须精确同源，授权不能放入 URL")
        token, _ = self.session(request)
        # 已持有 resume 票据的会话可多占一个名额：接回时原 WebSocket 可能尚未注销。
        if sum(len(items) for items in self.sockets.values()) >= 2 + any(item["session"] == token for item in self.terminal_parked.values()):
            raise ValueError("终端会话数量已达上限")
        ws = web.WebSocketResponse(max_msg_size=16384, heartbeat=15, compress=False)
        self.sockets.setdefault(token, set()).add(ws)
        writer = None
        resume_ticket, parked = None, False
        try:
            await ws.prepare(request)
            first = await asyncio.wait_for(ws.receive(), 5)
            if first.type != WSMsgType.TEXT:
                raise TerminalRefused("ticket", "终端授权缺失，请重新连接")
            data = json.loads(first.data)
            if not isinstance(data, dict) or not isinstance(data.get("ticket"), str):
                raise TerminalRefused("ticket", "终端授权格式无效，请重新连接")
            ticket = data.get("ticket")
            entry = self.terminal_parked.get(ticket)
            resuming = entry is not None and entry["session"] == token and self.sessions.get(token, touch=False)
            # 接回复用原 PTY 连接并顶替原 WebSocket，不占新的会话名额。
            if not resuming and sum(len(items) for items in self.sockets.values()) - 1 >= 2:
                raise TerminalRefused("limit", "终端会话数量已达上限，请先关闭其他终端")
            resumed = None
            if resuming:
                # 浏览器可能在原连接的断开处理完成前就发起接回：最多等待 10 秒让其登记为 parked。
                deadline = time.monotonic() + TERMINAL_RESUME_WAIT_SECONDS
                while entry["state"] == "attached" and time.monotonic() < deadline:
                    await asyncio.sleep(0.1)
                if entry["state"] == "parked" and self.terminal_parked.pop(ticket, None) is entry:
                    resumed = entry
            if resumed is not None:
                resumed["expiry"].cancel()
                reader, writer = resumed["reader"], resumed["writer"]
                await send_message(writer, {"type": "resume"})
            else:
                if ticket not in self.terminal_grants:
                    raise TerminalRefused("ticket", "终端授权已失效，请重新连接")
                try:
                    self.sessions.consume(ticket, token)
                except ValueError as exc:
                    raise TerminalRefused("ticket", "终端授权已过期或已使用，请重新连接") from exc
                grant = self.terminal_grants.pop(ticket)
                try:
                    reader, writer = await connect(self.broker_path)
                    await send_message(writer, {"operation": "terminal.open", "params": {"ticket": grant["broker"]}})
                except (OSError, ValueError, TimeoutError) as exc:
                    raise TerminalRefused("unavailable", "维护服务不可用，请稍后重试") from exc
            resume_ticket = secrets.token_urlsafe(32)
            self.terminal_parked[resume_ticket] = {
                "session": token, "reader": reader, "writer": writer, "expiry": None, "state": "attached"}
            await ws.send_json({"type": "attached", "resume": resume_ticket})

            async def upstream():
                window, frames, amount = time.monotonic(), 0, 0
                async for message in ws:
                    if not self.sessions.get(token, touch=False):
                        raise ValueError("会话已过期")
                    if message.type != WSMsgType.TEXT:
                        raise ValueError("终端只接受文本协议帧")
                    now = time.monotonic()
                    if now - window >= 1:
                        window, frames, amount = now, 0, 0
                    frames += 1
                    amount += len(message.data.encode())
                    if frames > 100 or amount > 32768:
                        raise ValueError("终端帧速率超限")
                    self.sessions.get(token)
                    data = json.loads(message.data)
                    if not isinstance(data, dict):
                        raise ValueError("终端帧无效")
                    await send_message(writer, data)

            async def deliver(data):
                pending = asyncio.create_task(ws.send_json(data))
                try:
                    done, _ = await asyncio.wait({pending}, timeout=5)
                    if not done:
                        # 浏览器接收缓慢：暂停 PTY 读取让输出停留在内核缓冲，而不是直接断开。
                        await send_message(writer, {"type": "pause"})
                        done, _ = await asyncio.wait({pending}, timeout=120)
                        await send_message(writer, {"type": "resume"})
                    if not done:
                        raise ValueError("终端客户端长时间无响应")
                    await pending
                finally:
                    if not pending.done():
                        pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)

            async def downstream():
                while True:
                    data = await read_message(reader, timeout=900)
                    if data.get("type") == "pong":
                        continue
                    await deliver(data)
                    if data.get("type") == "closed" or "error" in data:
                        return

            async def expiry():
                # 会话有效期间每 30 秒向 broker 发应用层心跳，PTY 空闲不再触发 15 分钟读超时。
                last = time.monotonic()
                while self.sessions.get(token, touch=False):
                    await asyncio.sleep(2)
                    now = time.monotonic()
                    if now - last >= TERMINAL_KEEPALIVE_SECONDS:
                        last = now
                        try:
                            await send_message(writer, {"type": "ping"})
                        except (OSError, ValueError, TimeoutError):
                            return

            upstream_task = asyncio.create_task(upstream())
            downstream_task = asyncio.create_task(downstream())
            expiry_task = asyncio.create_task(expiry())
            tasks = [upstream_task, downstream_task, expiry_task]
            parked = False
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            failure = None
            for task in done:
                if not task.cancelled() and task.exception() is not None and failure is None:
                    failure = task.exception()
            browser_gone = upstream_task in done and downstream_task not in done
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if failure is not None:
                raise failure
            if browser_gone:
                # 浏览器先断开而 PTY 仍在：保留会话 60 秒，同一登录会话可用 resume 票据接回。
                parked = await self._park_terminal(resume_ticket)
        except TerminalRefused as exc:
            await self._terminal_failure(ws, exc.code, str(exc))
        except (ValueError, KeyError, OSError, TimeoutError, TypeError):
            await self._terminal_failure(ws, "closed", "终端连接已中断，请重新连接")
        finally:
            self.sockets[token].discard(ws)
            if not self.sockets[token]:
                del self.sockets[token]
            if resume_ticket and not parked:
                # 未进入 parked 的票据随连接作废；已登记给接回方的 writer 由接回方负责关闭。
                entry = self.terminal_parked.pop(resume_ticket, None)
                if entry:
                    entry["state"] = "closed"
                if writer:
                    writer.close()
                    await writer.wait_closed()
            await ws.close()
        return ws

    @staticmethod
    async def _terminal_failure(ws, code, message):
        # A close code alone cannot tell the browser why; the reason frame goes out first.
        try:
            await ws.send_json({"error": message, "code": code})
        except (OSError, ValueError, RuntimeError, TypeError):
            pass
        await ws.close(code=1008, message=b"terminal authorization or transport failure")

    def application(self):
        from aiohttp import web

        @web.middleware
        async def boundary(request, handler):
            try:
                self.check_request(request)
                response = await handler(request)
            except AuthenticationRequired:
                response = web.json_response({"error": "会话无效，请重新登录"}, status=401)
            except (ValueError, OSError, TimeoutError, KeyError, TypeError):
                response = web.json_response({"error": "请求被拒绝、会话失效或维护服务不可用"}, status=403)
            response.headers.update({"Content-Security-Policy": self.content_security_policy(request), **SECURITY_HEADERS})
            return response

        app = web.Application(middlewares=[boundary], client_max_size=65536)
        app.router.add_get("/api/bootstrap", self.bootstrap)
        app.router.add_post("/api/login", self.login)
        app.router.add_post("/api/logout", self.logout)
        app.router.add_get("/api/state", self.state)
        app.router.add_get("/api/metrics", self.metrics)
        app.router.add_post("/api/action", self.action)
        app.router.add_get("/api/files/roots", self.file_roots)
        for name in ("list", "read", "save", "mkdir", "rename", "delete"):
            app.router.add_post("/api/files/" + name, self._file_handler("files." + name))
        app.router.add_post("/api/files/upload", self.file_upload)
        app.router.add_post("/api/files/download", self.file_download)
        app.router.add_post("/api/manager/credentials", self.manager_credentials)
        app.router.add_post("/api/manager/listener", self.manager_listener)
        app.router.add_post("/api/terminal/grant", self.terminal_grant)
        app.router.add_get("/api/terminal", self.terminal)
        app.router.add_get("/", lambda request: web.FileResponse(self.assets / "index.html"))
        for name in ("app.js", "keygen.js", "style.css", "favicon.svg"):
            app.router.add_get("/" + name, lambda request, filename=name: web.FileResponse(self.assets / filename))
        app.router.add_static("/vendor", self.assets / "vendor", follow_symlinks=False)
        return app


def serve(config):
    from aiohttp import web
    if os.geteuid() == 0:
        raise ValueError("网页服务不得以 root 运行")
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise ValueError("需要 systemd 提供监听 socket")
    listener = socket.socket(fileno=3)
    address = listener.getsockname()
    if address[1] != config["port"] or address[0] not in ("0.0.0.0", "::"):
        raise ValueError("监听地址或端口与初始化配置不符")
    try:
        device = listener.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 256).rstrip(b"\0")
    except OSError:
        device = b""
    if device:
        raise ValueError("监听不得绑定单一接口")
    web.run_app(WebAPI(config).application(), sock=listener, access_log=None, print=None)
