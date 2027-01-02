import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import tempfile
import threading
import time
from urllib.parse import urlsplit

from .metrics import history_sample
from .operations import Operations


def _metrics_snapshot(scenario):
    now = time.time()

    def metric(identity, device, value, unit, source):
        return {"id": identity, "device": device, "value": value, "unit": unit,
                "source": source, "status": "ok" if value is not None else "unavailable",
                "reason": "合成演示值，非实机采样" if value is not None else "隔离演示：接口未提供整设备负载，不通过频率推算；非实机采样"}

    metrics = [
        metric("cpu.total", "cpu", 14.2, "%", "/proc/stat"),
        metric("memory.used_percent", "memory", 37.6, "%", "/proc/meminfo"),
        *[metric("thermal." + zone, zone, value, "°C", "/sys/class/thermal/" + zone + "/temp")
          for zone, value in (("thermal_zone1", 46.3), ("thermal_zone2", 44.1), ("thermal_zone3", 45.2))],
        metric("gpu.fb000000.gpu.frequency", "fb000000.gpu", 600000000, "Hz", "/sys/class/devfreq/fb000000.gpu/cur_freq"),
        metric("gpu.fb000000.gpu.load", "fb000000.gpu", None, "%", "/sys/class/devfreq/fb000000.gpu/load"),
        *[metric("npu.core" + str(core), "core" + str(core), value, "%", "/sys/kernel/debug/rknpu/load")
          for core, value in ((0, 0), (1, 12), (2, 100))],
        metric("npu.fdab0000.npu.frequency", "fdab0000.npu", 800000000, "Hz", "/sys/class/devfreq/fdab0000.npu/cur_freq"),
    ]
    if scenario == "npu-partial":
        next(item for item in metrics if item["id"] == "npu.core1").update(
            value=None, status="unavailable", reason="隔离演示：Core1 来源缺失，非实机采样")
    data = {"version": 1, "sample_time": now, "metrics": metrics,
            "info": {"thermal_types": {"thermal_zone1": "cpu-thermal", "thermal_zone2": "gpu-thermal", "thermal_zone3": "npu-thermal"},
                     "devfreq_drivers": {"fb000000.gpu": "panthor", "fdab0000.npu": "rknpu"},
                     "drm_drivers": {"card7": "panthor", "renderD157": "panthor", "card9": "rknpu", "renderD159": "rknpu"}}}
    history = []
    for index in range(30, -1, -1):
        entries = []
        if index != 15 and not (scenario == "metrics-offline" and index == 0):
            for item in metrics:
                entry = dict(item)
                if entry["value"] is not None:
                    if entry["id"] == "cpu.total":
                        entry["value"] += index % 9 * 1.1
                    elif entry["id"] == "memory.used_percent":
                        entry["value"] += index % 5 * 0.1
                    elif entry["id"].startswith("thermal."):
                        entry["value"] += index % 7 * 0.2
                    elif entry["id"] == "npu.core1":
                        entry["value"] += index % 5
                entries.append(entry)
        history.append(history_sample({**data, "sample_time": now - 2 * index, "metrics": entries}))
    if scenario == "metrics-offline":
        data.update(metrics=[], status="unavailable", reason="隔离演示：采集服务不可达；当前时间为演示响应时间，非实机采样")
    return {**data, "history": history}


def serve(port=8765, vendor=None):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("演示端口无效")
    assets = Path(__file__).resolve().parents[2] / "assets"
    if not assets.is_dir():
        assets = Path("/usr/share/haos-manager")
    csrf = secrets.token_urlsafe(32)
    lock = threading.Lock()
    with tempfile.TemporaryDirectory(prefix="haos-manager-demo-") as directory:
        operations = Operations(Path(directory), fixture=True)
        scenario = {"name": "normal"}
        stop_guard = threading.Event()

        def guard():
            while not stop_guard.wait(0.2):
                with lock:
                    try:
                        operations.ssh.expire()
                    except (ValueError, OSError, KeyError, TypeError):
                        print("隔离SSH守护停止：状态异常，需要手动检查；未操作真实SSH", flush=True)
                        return

        guard_thread = threading.Thread(target=guard, daemon=True)
        guard_thread.start()
        origin = f"http://127.0.0.1:{port}"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def respond(self, code, data, mime="application/json", extra=None):
                content = json.dumps(data, ensure_ascii=False, allow_nan=False).encode() if mime == "application/json" else data
                self.send_response(code)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", f"default-src 'self'; script-src 'self'; style-src 'self'; style-src-elem 'self' 'unsafe-inline'; style-src-attr 'unsafe-inline'; connect-src 'self' ws://127.0.0.1:{port}; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(content)

            def valid(self):
                return self.headers.get("Host") == f"127.0.0.1:{port}" and self.headers.get("Origin", origin) == origin

            def dispatch(self, operation, params):
                with lock:
                    return asyncio.run(operations.dispatch(operation, params))

            def file_download(self, data):
                import base64
                root, path = data.get("root"), data.get("path")
                first = self.dispatch("files.download", {"root": root, "path": path})
                if first.get("ok") is not True:
                    self.respond(200, {"result": first})
                    return
                chunks = [base64.b64decode(first["data"])]
                offset, identity = len(chunks[0]), first["identity"]
                while offset < first["size"]:
                    result = self.dispatch("files.download", {"root": root, "path": path,
                                                              "offset": offset, "identity": identity})
                    if result.get("ok") is not True:
                        self.respond(200, {"result": result})
                        return
                    chunk = base64.b64decode(result["data"])
                    chunks.append(chunk)
                    offset += len(chunk)
                    if result.get("eof"):
                        break
                name = path.rsplit("/", 1)[-1] if isinstance(path, str) else ""
                name = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "_" for ch in name) or "download"
                self.respond(200, b"".join(chunks), "application/octet-stream",
                             {"Content-Disposition": f'attachment; filename="{name}"'})

            def do_GET(self):
                if not self.valid():
                    self.respond(403, {"error": "演示只允许本地同源"})
                    return
                path = urlsplit(self.path).path
                if path == "/api/bootstrap":
                    self.respond(200, {"initialized": scenario["name"] != "uninitialized", "authenticated": scenario["name"] not in ("uninitialized", "login"), "demo": True, "csrf": csrf})
                elif path in ("/api/state", "/api/metrics", "/api/terminal", "/api/terminal/sessions", "/api/terminal/targets") and scenario["name"] in ("uninitialized", "login"):
                    self.respond(401, {"error": "隔离演示当前未授权；不接收真实凭据"})
                elif path == "/api/state":
                    data = self.dispatch("snapshot", {})
                    data["demo"] = True
                    data["scenario"] = scenario["name"]
                    self.respond(200, data)
                elif path == "/api/metrics":
                    self.respond(200, _metrics_snapshot(scenario["name"]))
                elif path == "/api/public/metrics":
                    query = dict(pair.split("=", 1) for pair in urlsplit(self.path).query.split("&") if "=" in pair)
                    if query.get("token") == "fixture-metrics-token":
                        self.respond(200, _metrics_snapshot(scenario["name"]))
                    else:
                        self.respond(403, {"error": "metrics token 无效"})
                elif path in ("/api/terminal", "/api/terminal/sessions", "/api/terminal/targets"):
                    self.respond(503, {"error": "演示不开放宿主 PTY；真实 PTY 已由隔离测试验证"})
                elif path == "/api/files/roots":
                    if scenario["name"] in ("uninitialized", "login"):
                        self.respond(401, {"error": "隔离演示当前未授权"})
                    else:
                        self.respond(200, {"result": self.dispatch("files.roots", {})})
                else:
                    allowed = {"/": "index.html", "/terminal": "terminal.html", "/app.js": "app.js", "/keygen.js": "keygen.js", "/style.css": "style.css", "/favicon.svg": "favicon.svg", "/terminal.html": "terminal.html", "/terminal.js": "terminal.js", "/terminal.css": "terminal.css", "/terminal-client.js": "terminal-client.js", "/vendor/xterm.js": "vendor/xterm.js", "/vendor/xterm.css": "vendor/xterm.css", "/vendor/addon-fit.js": "vendor/addon-fit.js", "/vendor/nacl-fast.min.js": "vendor/nacl-fast.min.js"}
                    file = assets / allowed[path] if path in allowed else None
                    if vendor is not None and path in ("/vendor/xterm.js", "/vendor/xterm.css", "/vendor/addon-fit.js", "/vendor/nacl-fast.min.js"):
                        file = Path(vendor) / path.rsplit("/", 1)[1]
                    if not file or not file.is_file():
                        self.respond(404, {"error": "资源不存在"})
                    else:
                        mime = "text/html; charset=utf-8" if file.suffix == ".html" else "text/css; charset=utf-8" if file.suffix == ".css" else "image/svg+xml" if file.suffix == ".svg" else "application/javascript; charset=utf-8"
                        self.respond(200, file.read_bytes(), mime)

            def do_POST(self):
                if not self.valid() or self.headers.get("X-CSRF-Token") != csrf:
                    self.respond(403, {"error": "演示同源或 CSRF 校验失败"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    file_route = self.path.startswith("/api/files/")
                    limit = 524288 if file_route else 65536
                    if not 0 < length <= limit:
                        if length > limit:
                            self.rfile.read(min(length, limit + 1))
                        raise ValueError("输入超限")
                    data = json.loads(self.rfile.read(length))
                    if not isinstance(data, dict):
                        raise ValueError("输入必须为对象")
                    if file_route:
                        if scenario["name"] in ("uninitialized", "login"):
                            self.respond(401, {"error": "隔离演示当前未授权"})
                            return
                        name = self.path[len("/api/files/"):]
                        if name == "download":
                            self.file_download(data)
                        elif name in ("list", "read", "save", "upload", "mkdir", "rename", "delete"):
                            self.respond(200, {"result": self.dispatch("files." + name, data)})
                        else:
                            raise ValueError("演示文件操作无效")
                    elif self.path == "/api/action":
                        operation, params = data.get("operation"), data.get("params", {})
                        if not isinstance(operation, str) or type(params) is not dict:
                            raise ValueError("演示操作与参数格式无效")
                        if operation != "demo.scenario" and scenario["name"] in ("uninitialized", "login"):
                            self.respond(401, {"error": "隔离演示当前未授权"})
                            return
                        if operation == "demo.scenario":
                            name = params.get("name")
                            metrics_only = ("metrics-offline", "npu-partial", "metrics-recovered")
                            if name not in ("normal", "ha-offline", "cli-offline", "supervisor-offline", "docker-offline", "rebuild-failure", "uninitialized", "login", *metrics_only):
                                raise ValueError("演示场景无效")
                            scenario["name"] = name
                            try:
                                result = self.dispatch(operation, {**params, "name": "normal" if name in metrics_only else name})
                                result["scenario"] = name
                            except ValueError:
                                result = {"scenario": name}
                        else:
                            result = self.dispatch(operation, params)
                        self.respond(200, {"result": result})
                    elif self.path == "/api/logout":
                        scenario["name"] = "login"
                        self.respond(200, {"success": True})
                    elif self.path in ("/api/terminal/grant", "/api/terminal/close", "/api/terminal/rename"):
                        self.respond(503, {"error": "隔离演示禁用真实宿主终端；不会启动 root shell"})
                    else:
                        raise ValueError("隔离演示不接收真实登录凭据")
                except (ValueError, TypeError, KeyError, OSError) as error:
                    self.respond(400, {"error": str(error)})

        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        print(f"隔离演示已监听 {origin}；不修改宿主，不连接 Docker，不开放 PTY", flush=True)
        try:
            server.serve_forever()
        finally:
            stop_guard.set()
            guard_thread.join(timeout=2)
            server.server_close()
