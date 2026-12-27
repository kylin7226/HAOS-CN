import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import stat
import struct
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


ADDRESS = "/run/supervisor/rock5b-ota.sock"
HOST = "rock5b-ota"
TOOL = "/usr/sbin/haos-rock5b-update"
STATE = Path("/mnt/data/rock5b-update")
CHUNK = 1024 * 1024
MAX_BUNDLE = 4 * 1024**3
MAX_JSON = 65536
VERSION = r"(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\.[1-9][0-9]{0,4}"
OTA_PATH = re.compile(r"/ota/(?P<version>" + VERSION + r")/haos_rock5b-(?P=version)\.raucb")


def valid_version(value):
    return (isinstance(value, str) and re.fullmatch(VERSION, value) is not None
            and all(int(part) <= 65535 for part in value.split(".")))


def peer_allowed(connection):
    try:
        if connection.family != socket.AF_UNIX:
            return False
        credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _, uid, _ = struct.unpack("3i", credentials)
        return uid == os.geteuid()
    except (OSError, struct.error):
        return False


class HelperError(Exception):
    pass


def run_helper(tool, args, output, timeout, limit):
    process = subprocess.Popen([str(tool), *args], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    deadline = time.monotonic() + timeout
    read_deadline = deadline - min(1, timeout / 10)
    size = 0
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = read_deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise HelperError()
                block = os.read(process.stdout.fileno(), CHUNK)
                if not block:
                    break
                size += len(block)
                if size > limit:
                    raise HelperError()
                output.write(block)
        if process.wait(timeout=max(0, read_deadline - time.monotonic())) != 0:
            raise HelperError()
        return size
    except (OSError, subprocess.SubprocessError) as error:
        raise HelperError() from error
    finally:
        process.stdout.close()
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=max(0, min(1, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            pass
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


class UpdateHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self.reply(404, {})

    def reply(self, status, value):
        body = json.dumps(value, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def parse_request(self):
        if not super().parse_request():
            return False
        hosts = self.headers.get_all("Host", [])
        target = self.requestline.split()[1]
        if (not peer_allowed(self.connection) or hosts != [HOST]
                or self.command != "GET" or target != self.path
                or "Transfer-Encoding" in self.headers or "Content-Length" in self.headers
                or (self.path not in ("/version", "/ready") and OTA_PATH.fullmatch(self.path) is None)):
            self.reply(404, {})
            return False
        return True

    def helper(self, *args):
        output = io.BytesIO()
        run_helper(self.server.tool, args, output, self.server.check_timeout, MAX_JSON)
        return output.getvalue()

    def do_GET(self):
        if self.path in ("/version", "/ready"):
            try:
                if self.path == "/ready":
                    self.helper("ready")
                    value = {}
                else:
                    status = json.loads(self.helper("check"))
                    candidate = status.get("candidate")
                    version = candidate.get("version") if isinstance(candidate, dict) else None
                    value = {"version": version if valid_version(version) else None}
            except (HelperError, OSError, ValueError, AttributeError):
                self.reply(503, {})
                return
            self.reply(200, value)
            return
        version = OTA_PATH.fullmatch(self.path).group("version")
        if not valid_version(version):
            self.reply(404, {})
            return
        if not self.server.preparing.acquire(blocking=False):
            self.reply(503, {})
            return
        try:
            self.download(version)
        finally:
            self.server.preparing.release()

    def download(self, version):
        response_started = False
        try:
            if self.server.state.is_symlink():
                raise HelperError()
            self.server.state.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w+b", prefix="http.", dir=self.server.state) as bundle:
                try:
                    size = run_helper(self.server.tool, ("prepare", version), bundle,
                                      self.server.prepare_timeout, min(self.server.max_bundle, MAX_BUNDLE))
                    bundle.flush()
                    if (not 0 < size <= min(self.server.max_bundle, MAX_BUNDLE)
                            or os.fstat(bundle.fileno()).st_size != size):
                        raise HelperError()
                    bundle.seek(0)
                    digest = hashlib.sha256()
                    while block := bundle.read(CHUNK):
                        digest.update(block)
                    bundle.seek(0)
                except (HelperError, OSError):
                    self.reply(503, {})
                    return
                response_started = True
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("X-Rock5b-SHA256", digest.hexdigest())
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while block := bundle.read(CHUNK):
                    self.wfile.write(block)
        except HelperError:
            self.reply(503, {})
        except OSError:
            if not response_started:
                self.reply(503, {})


class UpdateServer(ThreadingHTTPServer):
    address_family = socket.AF_UNIX
    daemon_threads = True
    check_timeout = 20
    prepare_timeout = 1900
    max_bundle = MAX_BUNDLE

    def __init__(self, address=ADDRESS, *, tool=TOOL, state=STATE):
        address = os.fspath(address)
        if not Path(address).is_absolute() or "\x00" in address:
            raise ValueError("An absolute Unix socket path is required")
        self.socket_path = Path(address)
        self.bound_identity = None
        self.tool = tool
        self.state = Path(state)
        self.preparing = threading.BoundedSemaphore(1)
        super().__init__(address, UpdateHandler)

    def socket_identity(self):
        info = self.socket_path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise FileExistsError(errno.EEXIST, "Unsafe socket address", str(self.socket_path))
        return info.st_dev, info.st_ino

    def server_bind(self):
        self.socket_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.socket_path.parent.is_symlink():
            raise FileExistsError(errno.EEXIST, "Unsafe socket directory", str(self.socket_path.parent))
        try:
            identity = self.socket_identity()
        except FileNotFoundError:
            identity = None
        if identity is not None:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(1)
                try:
                    probe.connect(self.server_address)
                except OSError as error:
                    if error.errno != errno.ECONNREFUSED:
                        raise FileExistsError(errno.EEXIST, "Socket is not stale", self.server_address) from error
                else:
                    raise FileExistsError(errno.EEXIST, "Socket is already listening", self.server_address)
            if self.socket_identity() != identity:
                raise FileExistsError(errno.EEXIST, "Socket address changed", self.server_address)
            self.socket_path.unlink()
        previous_umask = os.umask(0o177)
        try:
            self.socket.bind(self.server_address)
        finally:
            os.umask(previous_umask)
        self.bound_identity = self.socket_identity()
        self.socket_path.chmod(0o600)
        self.server_name = HOST
        self.server_port = 0

    def server_close(self):
        super().server_close()
        identity, self.bound_identity = self.bound_identity, None
        if identity is not None:
            try:
                info = self.socket_path.lstat()
            except FileNotFoundError:
                return
            if (stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid()
                    and (info.st_dev, info.st_ino) == identity):
                self.socket_path.unlink()

    def handle_error(self, request, client_address):
        pass


def main():
    with UpdateServer() as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
