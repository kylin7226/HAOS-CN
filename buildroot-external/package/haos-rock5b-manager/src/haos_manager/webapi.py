import asyncio
import base64
import hashlib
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
from .protocol import close_writer, connect, read_message, rpc, send_message
from .terminal import TerminalManager, TerminalRefused

COOKIE = "haos_manager_session"
FILE_BODY_LIMIT = 512 * 1024
TERMINAL_KEEPALIVE_SECONDS = 30
TERMINAL_SOCKET_LIMIT = TerminalManager.MAX_SESSIONS
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "style-src-elem 'self' 'unsafe-inline'; style-src-attr 'unsafe-inline'; connect-src 'self'{ws}; "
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
        ws = f" ws://{host}" if re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host) else ""
        csp = CSP.format(ws=ws)
        if getattr(request, "path", "") == "/terminal":
            # The standalone terminal page may be embedded by a LAN dashboard
            # (e.g. a Home Assistant iframe card); every other page stays unf framed.
            csp = csp.replace("frame-ancestors 'none'", "frame-ancestors 'self' http: https:")
        return csp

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

    @staticmethod
    def owner(token):
        return hashlib.sha256(token.encode()).hexdigest()

    async def revoke(self, token):
        self.sessions.revoke(token)
        if not token:
            return
        for ticket, grant in list(self.terminal_grants.items()):
            if grant["session"] == token:
                del self.terminal_grants[ticket]
        try:
            await asyncio.wait_for(self.call("terminal.close_owner", {"owner": self.owner(token)}), 5)
        except (ValueError, OSError, TimeoutError, KeyError, TypeError):
            pass
        for ws in list(self.sockets.get(token, ())):
            await ws.close(code=1008, message=b"session revoked")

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

    async def public_metrics(self, request):
        from aiohttp import web
        token = request.query.get("token")
        if not isinstance(token, str) or not 1 <= len(token) <= 128:
            raise ValueError("metrics token 无效")
        check = await self.call("metrics.token", {"action": "verify", "token": token})
        if not (isinstance(check, dict) and check.get("valid") is True):
            raise ValueError("metrics token 无效")
        return web.json_response(await self.call("metrics"))

    async def action(self, request):
        from aiohttp import web
        self.session(request, csrf=True)
        data = await self.body(request)
        operation, params = data.get("operation"), data.get("params", {})
        if operation not in OPERATIONS or operation == "snapshot" or operation.startswith("manager.") or not isinstance(params, dict):
            raise ValueError("动作不受支持")
        result = await self.call(operation, params)
        response = web.json_response({"result": result})
        if operation == "ssh.confirm_disable" and result.get("ok") is True and result.get("status") == "committed":
            await self.revoke_all()
            response.del_cookie(COOKIE, path="/")
        return response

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
        self.terminal_grants = {key: value for key, value in self.terminal_grants.items()
                                if value["expires"] > time.monotonic() and self.sessions.get(value["session"], touch=False)}
        if len(self.terminal_grants) >= 8:
            raise ValueError("终端授权数量超限")
        target = data.get("target")
        session_id = data.get("session")
        if target is not None and (not isinstance(target, str) or not target or len(target) > 64):
            raise ValueError("终端目标无效")
        if session_id is not None and (not isinstance(session_id, str) or not session_id or len(session_id) > 64):
            raise ValueError("终端会话无效")
        local_target = target if isinstance(target, str) else (session_id or "")
        # Reserve the local one-time ticket first; if the broker grant fails the
        # local ticket is rolled back so no half-issued authorization survives.
        try:
            ticket = self.sessions.grant(token, local_target)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        params = {"target": target, "confirm": True, "owner": self.owner(token)}
        if session_id is not None:
            params["session"] = session_id
        try:
            result = await self.call("terminal.grant", params)
        except ValueError as exc:
            self.sessions.tickets.pop(ticket, None)
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, TimeoutError):
            self.sessions.tickets.pop(ticket, None)
            return web.json_response({"error": "维护服务不可用，请稍后重试"}, status=503)
        except BaseException:
            self.sessions.tickets.pop(ticket, None)
            raise
        self.terminal_grants[ticket] = {"session": token, "broker": result["ticket"], "expires": time.monotonic() + 30}
        return web.json_response({"ticket": ticket})

    async def terminal_sessions(self, request):
        from aiohttp import web
        token, _ = self.session(request)
        try:
            result = await self.call("terminal.list", {"owner": self.owner(token)})
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, TimeoutError):
            return web.json_response({"error": "维护服务不可用，请稍后重试"}, status=503)
        return web.json_response({"result": result})

    async def terminal_targets(self, request):
        from aiohttp import web
        self.session(request)
        try:
            state = await self.call("snapshot")
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, TimeoutError):
            return web.json_response({"error": "维护服务不可用，请稍后重试"}, status=503)
        targets = [{"id": "host", "label": "宿主（root）"}]
        for container in state.get("containers", []) if isinstance(state, dict) else []:
            if not isinstance(container, dict):
                continue
            if (container.get("status") != "running"
                    or container.get("category") not in ("managed", "independent")
                    or container.get("name") == "hassio_observer"):
                continue
            identity = container.get("id")
            if not isinstance(identity, str) or len(identity) != 64 or any(ch not in "0123456789abcdef" for ch in identity):
                continue
            name = container.get("name")
            targets.append({"id": identity, "label": name if isinstance(name, str) and name else "容器 " + identity[:12]})
        return web.json_response({"result": {"targets": targets}})

    async def terminal_close(self, request):
        from aiohttp import web
        token, _ = self.session(request, csrf=True)
        data = await self.body(request)
        session_id = data.get("session")
        if not isinstance(session_id, str) or not session_id or len(session_id) > 64:
            return web.json_response({"error": "终端会话无效"}, status=400)
        try:
            result = await self.call("terminal.close", {"owner": self.owner(token), "session": session_id})
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, TimeoutError):
            return web.json_response({"error": "维护服务不可用，请稍后重试"}, status=503)
        return web.json_response({"result": result})

    async def terminal_rename(self, request):
        from aiohttp import web
        token, _ = self.session(request, csrf=True)
        data = await self.body(request)
        session_id = data.get("session")
        if not isinstance(session_id, str) or not session_id or len(session_id) > 64:
            return web.json_response({"error": "终端会话无效"}, status=400)
        try:
            result = await self.call("terminal.rename", {
                "owner": self.owner(token), "session": session_id, "title": data.get("title")})
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, TimeoutError):
            return web.json_response({"error": "维护服务不可用，请稍后重试"}, status=503)
        return web.json_response({"result": result})

    async def terminal(self, request):
        from aiohttp import web, WSMsgType
        if request.headers.get("Origin") != self.request_origin(request) or request.query_string:
            raise ValueError("终端必须精确同源，授权不能放入 URL")
        token, _ = self.session(request)
        if sum(len(items) for items in self.sockets.values()) >= TERMINAL_SOCKET_LIMIT:
            raise ValueError("终端连接数量已达上限")
        ws = web.WebSocketResponse(max_msg_size=16384, heartbeat=15, compress=False)
        self.sockets.setdefault(token, set()).add(ws)
        writer = None
        try:
            await ws.prepare(request)
            first = await asyncio.wait_for(ws.receive(), 5)
            if first.type != WSMsgType.TEXT:
                raise TerminalRefused("ticket", "终端授权缺失，请重新连接")
            data = json.loads(first.data)
            if not isinstance(data, dict) or not isinstance(data.get("ticket"), str):
                raise TerminalRefused("ticket", "终端授权格式无效，请重新连接")
            ticket = data.get("ticket")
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
            await ws.send_json({"type": "attached"})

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

            async def keepalive():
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
            keepalive_task = asyncio.create_task(keepalive())
            tasks = [upstream_task, downstream_task, keepalive_task]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            failure = None
            for task in done:
                if not task.cancelled() and task.exception() is not None and failure is None:
                    failure = task.exception()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if failure is not None:
                raise failure
        except TerminalRefused as exc:
            await self._terminal_failure(ws, exc.code, str(exc))
        except (ValueError, KeyError, OSError, TimeoutError, TypeError):
            await self._terminal_failure(ws, "closed", "终端连接已中断，请重新连接")
        finally:
            self.sockets[token].discard(ws)
            if not self.sockets[token]:
                del self.sockets[token]
            if writer:
                await close_writer(writer)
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
        app.router.add_get("/api/public/metrics", self.public_metrics)
        app.router.add_post("/api/action", self.action)
        app.router.add_get("/api/files/roots", self.file_roots)
        for name in ("list", "read", "save", "mkdir", "rename", "delete"):
            app.router.add_post("/api/files/" + name, self._file_handler("files." + name))
        app.router.add_post("/api/files/upload", self.file_upload)
        app.router.add_post("/api/files/download", self.file_download)
        app.router.add_post("/api/manager/credentials", self.manager_credentials)
        app.router.add_post("/api/manager/listener", self.manager_listener)
        app.router.add_post("/api/terminal/grant", self.terminal_grant)
        app.router.add_get("/api/terminal/sessions", self.terminal_sessions)
        app.router.add_get("/api/terminal/targets", self.terminal_targets)
        app.router.add_post("/api/terminal/close", self.terminal_close)
        app.router.add_post("/api/terminal/rename", self.terminal_rename)
        app.router.add_get("/api/terminal", self.terminal)
        app.router.add_get("/", lambda request: web.FileResponse(self.assets / "index.html"))
        app.router.add_get("/terminal", lambda request: web.FileResponse(self.assets / "terminal.html"))
        for name in ("app.js", "keygen.js", "style.css", "favicon.svg", "terminal.html", "terminal.js", "terminal.css", "terminal-client.js"):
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
