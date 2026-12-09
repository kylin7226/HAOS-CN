import concurrent.futures
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import queue
import socket
import stat
import struct
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from test_rock5b_ota import BUNDLE, HostOtaFixture, LIBRARY, release


SPEC = importlib.util.spec_from_file_location("rock5b_ota_server", LIBRARY / "server.py")
SERVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVER)
OTA = "/ota/18.5.0.1/haos_rock5b-18.5.0.1.raucb"


class OtaServerTests(HostOtaFixture):
    def setUp(self):
        super().setUp()
        self.tool.chmod(0o755)
        environment = patch.dict(os.environ, self.env, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.address = self.base / "supervisor/rock5b-ota.sock"
        self.server = SERVER.UpdateServer(self.address, tool=self.tool, state=self.base / "state")
        self.server.completed = queue.Queue()

        class Handler(SERVER.UpdateHandler):
            def finish(self):
                try:
                    super().finish()
                finally:
                    self.server.completed.put(None)

        self.server.RequestHandlerClass = Handler
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def request(self, path="/version", method="GET", headers=None):
        connection = http.client.HTTPConnection(SERVER.HOST, timeout=5)
        connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.sock.settimeout(5)
            connection.sock.connect(self.server.server_address)
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in ([("Host", SERVER.HOST)] if headers is None else headers):
                connection.putheader(name, value)
            connection.endheaders()
            response = connection.getresponse()
            result = response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()
        self.server.completed.get(timeout=5)
        return result

    def rejected(self, result, status=503):
        code, headers, body = result
        self.assertEqual(code, status)
        self.assertNotIn("Location", headers)
        self.assertNotIn("X-Rock5b-SHA256", headers)
        self.assertNotEqual(body, BUNDLE)
        self.assertNotIn(b"credential", body)
        self.assertEqual(headers.get("Cache-Control"), "no-store")

    def no_temporary_files(self):
        self.assertEqual(list((self.base / "state").glob("http.*")), [])
        self.assertEqual(list((self.base / "state").glob("work.*")), [])

    def fake_tool(self, source):
        self.tool.write_text(f"#!{sys.executable}\n" + source)

    def test_real_shell_download_hash_length_and_cleanup(self):
        status, headers, body = self.request(OTA)
        self.assertEqual(status, 200)
        self.assertEqual(body, BUNDLE)
        self.assertEqual(headers["Content-Length"], str(len(BUNDLE)))
        self.assertEqual(headers["X-Rock5b-SHA256"], hashlib.sha256(BUNDLE).hexdigest())
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertFalse((self.base / "installed").exists())
        self.assertFalse((self.base / "state/pending.json").exists())
        self.assertFalse(any(call[0] in ("reboot", "systemctl", "ha") or
                             (call[0] == "rauc" and "install" in call) for call in self.calls()))
        self.no_temporary_files()

    def test_real_shell_binary_larger_than_copy_chunk_is_unchanged(self):
        payload = bytes(range(256)) * (SERVER.CHUNK // 256 * 2 + 1)
        entry, index = release()
        for asset in entry["assets"]:
            if asset["name"] == index["bundle"]["name"]:
                asset["size"] = len(payload)
        index["bundle"].update(size=len(payload), sha256=hashlib.sha256(payload).hexdigest())
        self.write("page1.json", [entry])
        self.write("rock5b-18.5-r1.json", index)
        (self.base / "bundle.raucb").write_bytes(payload)
        code, headers, body = self.request(OTA)
        self.assertEqual(code, 200)
        self.assertEqual(body, payload)
        self.assertEqual(headers["Content-Length"], str(len(payload)))
        self.assertEqual(headers["X-Rock5b-SHA256"], hashlib.sha256(payload).hexdigest())
        self.no_temporary_files()

    def test_version_checks_afresh_and_never_uses_stale_status(self):
        status, headers, body = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"version": "18.5.0.1"})
        self.assertEqual(headers["Cache-Control"], "no-store")
        original = self.status()
        (self.base / "network-fail").touch()
        self.rejected(self.request())
        self.assertEqual(self.status(), original)
        (self.base / "network-fail").unlink()
        self.add_release("18.6")
        self.assertEqual(json.loads(self.request()[2]), {"version": "18.6.0.1"})
        self.current("18.6.0.1")
        self.assertEqual(json.loads(self.request()[2]), {"version": None})
        self.no_temporary_files()

    def test_version_candidate_must_be_strict_positive_revision(self):
        response = self.base / "check-response"
        self.fake_tool(f"import pathlib, sys\nsys.stdout.buffer.write(pathlib.Path({str(response)!r}).read_bytes())\n")
        for version in (None, 123, "18.5", "18.5.0.0", "18.05.0.1", "18.5.0.65536", "65536.0.0.1",
                        "18.5.0.1\n", "18.5.dev123", "18.5.0.1?credential", "18.5.0.1"):
            with self.subTest(version=version):
                response.write_text(json.dumps({"candidate": {"version": version}}))
                code, _, body = self.request()
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body), {"version": "18.5.0.1" if version == "18.5.0.1" else None})
        for candidate in (None, [], "18.5.0.1", {"version": "65535.65535.65535.65535"}):
            response.write_text(json.dumps({"candidate": candidate}))
            self.assertEqual(json.loads(self.request()[2]),
                             {"version": candidate["version"] if isinstance(candidate, dict) else None})
        for invalid in (b"invalid credential", b"[]", b"null"):
            response.write_bytes(invalid)
            self.rejected(self.request())

    def test_ready_is_network_free_and_runtime_lock_does_not_block_download(self):
        import fcntl
        (self.base / "network-fail").touch()
        code, _, body = self.request("/ready")
        self.assertEqual((code, body), (200, b"{}"))
        self.assertFalse(any(call[0] == "curl" for call in self.calls()))
        (self.base / "network-fail").unlink()
        with (self.base / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.rejected(self.request())
            self.assertEqual(self.request("/ready")[0], 200)
            self.assertEqual(self.request(OTA)[2], BUNDLE)
        (self.base / "busy").touch()
        self.rejected(self.request("/ready"))
        self.rejected(self.request(OTA))
        self.no_temporary_files()

    def test_http_validation_failures_never_emit_success_or_bundle_headers(self):
        _, original = release()
        manifest = {"compatible": "haos-rock5b", "version": "18.5.0.1", "format": "verity"}
        for case in ("hash", "untrusted", "manifest", "short", "missing", "index-board",
                     "index-path", "pending", "download-pending", "network", "wrong-host"):
            with self.subTest(case=case):
                self.current("18.5")
                self.write("rock5b-18.5-r1.json", original)
                self.write("page1.json", self.entries)
                self.write("manifest.json", manifest)
                (self.base / "bundle.raucb").write_bytes(BUNDLE)
                for name in ("untrusted", "download-pending", "network-fail", "state/pending.json"):
                    (self.base / name).unlink(missing_ok=True)
                if case == "hash":
                    self.write("rock5b-18.5-r1.json", dict(original, bundle=dict(original["bundle"], sha256="0" * 64)))
                elif case == "untrusted":
                    (self.base / "untrusted").touch()
                elif case == "manifest":
                    self.write("manifest.json", dict(manifest, compatible="haos-green"))
                elif case == "short":
                    (self.base / "bundle.raucb").write_bytes(BUNDLE[:-1])
                elif case == "missing":
                    self.write("page1.json", [])
                elif case == "index-board":
                    self.write("rock5b-18.5-r1.json", dict(original, board="green"))
                elif case == "index-path":
                    self.write("rock5b-18.5-r1.json", dict(original, bundle=dict(original["bundle"], name="https://official/credential")))
                elif case == "pending":
                    (self.base / "state").mkdir(exist_ok=True)
                    self.write("state/pending.json", {"boot_id": "first-boot", "version": "18.5.0.1"})
                elif case == "wrong-host":
                    self.current("18.5", "green")
                else:
                    (self.base / ("network-fail" if case == "network" else case)).touch()
                self.rejected(self.request(OTA))
                self.no_temporary_files()
                self.assertFalse((self.base / "installed").exists())

    def test_rejects_board_version_query_percent_absolute_and_host_bypasses(self):
        paths = ("/", "/status", "/version?", "/ready?credential=x", "/%76ersion", "//version",
                 "http://172.30.32.1:18285/version", "http://rock5b-ota/version",
                 "http://rock5b-ota" + OTA, "https://official/ota/18.5.0.1/haos_rock5b-18.5.0.1.raucb",
                 "/ota/18.5.0.1/haos_green-18.5.0.1.raucb", "/ota/18.5.0.1/haos_rock5b-18.5.0.2.raucb",
                 "/ota/18.5.0.1/../haos_rock5b-18.5.0.1.raucb", OTA + "?credential=x", OTA + "/",
                 OTA.replace("18.5.0.1", "18.05.0.1"), OTA.replace("18.5.0.1", "18.5.0.0"),
                 OTA.replace("18.5.0.1", "18.5.0.65536"), OTA.replace("18.5.0.1", "65536.5.0.1"),
                 OTA.replace("18.5.0.1", "18.5.0.%31"), OTA.replace("18.5.0.1", "18.5.0.1%0a"))
        for path in paths:
            with self.subTest(path=path):
                self.rejected(self.request(path), 404)
        good = SERVER.HOST
        for headers in ([], [("Host", "official:18285")], [("Host", "172.30.32.2:18285")],
                        [("Host", "172.30.32.1:18285")], [("Host", good + ":18285")],
                        [("Host", good + ":80")], [("Host", "Rock5b-ota")],
                        [("Host", good), ("Host", good)], [("Host", good + ".")],
                        [("Host", good), ("Content-Length", "0")],
                        [("Host", good), ("Transfer-Encoding", "chunked")]):
            with self.subTest(headers=headers):
                self.rejected(self.request(headers=headers), 404)
        for method in ("POST", "PUT", "DELETE", "HEAD", "OPTIONS"):
            self.rejected(self.request(OTA, method=method), 404)
        with patch.object(SERVER, "peer_allowed", return_value=False):
            self.rejected(self.request(), 404)
        self.assertEqual(self.calls(), [])
        self.no_temporary_files()

    def test_only_one_prepare_while_version_and_ready_remain_independent(self):
        entered = threading.Event()
        release_download = threading.Event()
        original = SERVER.run_helper

        def blocked(tool, args, *other):
            if args[0] == "prepare":
                entered.set()
                if not release_download.wait(5):
                    raise SERVER.HelperError()
            return original(tool, args, *other)

        with patch.object(SERVER, "run_helper", side_effect=blocked), concurrent.futures.ThreadPoolExecutor(1) as pool:
            download = pool.submit(self.request, OTA)
            try:
                self.assertTrue(entered.wait(5))
                self.rejected(self.request(OTA))
                self.assertEqual(self.request()[0], 200)
                self.assertEqual(self.request("/ready")[0], 200)
            finally:
                release_download.set()
            self.assertEqual(download.result(timeout=5)[2], BUNDLE)
        self.assertEqual(self.request(OTA)[2], BUNDLE)
        self.no_temporary_files()

    def test_bounded_stdout_and_bundle_size_fail_closed(self):
        self.fake_tool("import sys\nsys.stdout.buffer.write(b'credential' * 10000)\n")
        self.rejected(self.request())
        self.server.max_bundle = 8
        self.rejected(self.request(OTA))
        self.no_temporary_files()
        for size in (0, SERVER.MAX_BUNDLE + 1):
            def sparse(tool, args, output, timeout, limit):
                output.truncate(size)
                return size
            with patch.object(SERVER, "run_helper", side_effect=sparse):
                self.rejected(self.request(OTA))
            self.no_temporary_files()

    def test_timeout_kills_own_helper_and_sigterm_resistant_descendant(self):
        parent = self.base / "parent.pid"
        child = self.base / "child.pid"
        child_code = ("import os, pathlib, signal, sys; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                      f"pathlib.Path({str(child)!r}).write_text(str(os.getpid())); "
                      "sys.stdout.write('partial credential'); sys.stdout.flush(); signal.pause()")
        self.fake_tool("import os, pathlib, signal, subprocess, sys\n"
                       "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                       f"pathlib.Path({str(parent)!r}).write_text(str(os.getpid()))\n"
                       f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
                       "signal.pause()\n")
        self.server.check_timeout = 0.5
        self.server.prepare_timeout = 0.5
        for endpoint in ("/version", "/ready", OTA):
            with self.subTest(endpoint=endpoint):
                started = time.monotonic()
                self.rejected(self.request(endpoint))
                self.assertLess(time.monotonic() - started, 1)
                for path in (parent, child):
                    pid = int(path.read_text())
                    stat = Path(f"/proc/{pid}/stat")
                    self.assertTrue(not stat.exists() or stat.read_text().split()[2] == "Z", f"helper {pid} still running")
                self.no_temporary_files()
        self.fake_tool("import sys\nsys.stdout.buffer.write(b'fixture')\n")
        self.assertEqual(self.request(OTA)[0], 200)
        self.no_temporary_files()

    def test_closed_client_and_unsafe_state_leave_no_temp_bundle(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(self.server.server_address)
            connection.sendall(f"GET {OTA} HTTP/1.0\r\nHost: {SERVER.HOST}\r\n\r\n".encode())
        self.server.completed.get(timeout=5)
        self.no_temporary_files()
        unsafe = self.base / "unsafe-state"
        unsafe.symlink_to(self.base / "state", target_is_directory=True)
        self.server.state = unsafe
        self.rejected(self.request(OTA))
        self.no_temporary_files()
        self.server.state = self.base / "not-directory"
        self.server.state.write_text("credential")
        self.rejected(self.request(OTA))

    def test_unix_socket_permissions_family_and_existing_directory_mode(self):
        info = self.address.lstat()
        self.assertTrue(stat.S_ISSOCK(info.st_mode))
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertEqual(info.st_uid, os.geteuid())
        self.assertEqual(stat.S_IMODE(self.address.parent.stat().st_mode), 0o700)
        self.assertEqual(self.server.socket.family, socket.AF_UNIX)
        self.assertEqual(self.server.socket.getsockname(), str(self.address))
        self.assertEqual((self.server.server_name, self.server.server_port), ("rock5b-ota", 0))
        directory = self.base / "existing"
        directory.mkdir(mode=0o755)
        directory.chmod(0o755)
        address = directory / "ota.sock"
        previous_umask = os.umask(0)
        try:
            original = SERVER.UpdateServer.server_activate

            def activate(server):
                self.assertEqual(stat.S_IMODE(address.stat().st_mode), 0o600)
                original(server)

            with patch.object(SERVER.UpdateServer, "server_activate", activate):
                with SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state") as server:
                    self.assertEqual(server.socket.family, socket.AF_UNIX)
                    self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o755)
            self.assertEqual(os.umask(0), 0)
        finally:
            os.umask(previous_umask)
        self.assertFalse(address.exists())
        for address in (("127.0.0.1", 0), "relative.sock", "\x00abstract"):
            with self.subTest(address=address), patch.object(SERVER.socket, "socket") as constructor:
                with self.assertRaises((TypeError, ValueError)):
                    SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
                constructor.assert_not_called()

    def test_same_uid_stale_socket_is_recovered_and_closed_cleanly(self):
        address = self.base / "stale.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(address))
        self.assertTrue(stat.S_ISSOCK(address.lstat().st_mode))
        with SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state") as recovered:
            self.assertEqual(stat.S_IMODE(address.stat().st_mode), 0o600)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(5)
                client.connect(str(address))
                peer, _ = recovered.get_request()
                with peer:
                    self.assertTrue(SERVER.peer_allowed(peer))
        self.assertFalse(address.exists())
        recovered.server_close()
        self.assertFalse(address.exists())

    def test_live_socket_is_refused_without_unlinking_or_disrupting_listener(self):
        address = self.base / "live.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(address))
            listener.listen(5)
            listener.settimeout(5)
            original = address.lstat()
            with self.assertRaises(FileExistsError):
                SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
            self.assertEqual(address.lstat(), original)
            probe, _ = listener.accept()
            with probe:
                self.assertEqual(probe.recv(1), b"")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.connect(str(address))
                peer, _ = listener.accept()
                with peer:
                    client.sendall(b"still live")
                    self.assertEqual(peer.recv(10), b"still live")

    def test_symlink_and_non_socket_addresses_are_refused_without_changes(self):
        address = self.base / "unsafe.sock"
        for kind in ("file", "directory", "socket-link", "dangling-link"):
            with self.subTest(kind=kind):
                if kind == "file":
                    address.write_text("credential")
                elif kind == "directory":
                    address.mkdir()
                else:
                    address.symlink_to(self.address if kind == "socket-link" else self.base / "absent")
                original = address.lstat()
                with self.assertRaises(FileExistsError):
                    SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
                self.assertEqual(address.lstat(), original)
                if kind == "file":
                    self.assertEqual(address.read_text(), "credential")
                if kind == "directory":
                    address.rmdir()
                else:
                    address.unlink()
        self.assertEqual(self.request("/ready")[0], 200)

    def test_other_uid_socket_is_refused_before_probe_without_root(self):
        address = self.base / "foreign.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(address))
        original = address.lstat()
        real_lstat = Path.lstat

        def lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            if path == address:
                fields = list(info)
                fields[4] = os.geteuid() + 1
                return os.stat_result(fields)
            return info

        with patch.object(Path, "lstat", lstat), patch.object(socket.socket, "connect") as connect:
            with self.assertRaises(FileExistsError):
                SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
            connect.assert_not_called()
        self.assertEqual(address.lstat(), original)

    def test_probe_errors_and_changed_stale_inode_fail_closed(self):
        address = self.base / "probe.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(address))
        original = address.lstat()
        for error in (PermissionError(SERVER.errno.EACCES, "denied"), TimeoutError(),
                      FileNotFoundError(SERVER.errno.ENOENT, "gone")):
            with self.subTest(error=error), patch.object(socket.socket, "connect", side_effect=error):
                with self.assertRaises(FileExistsError):
                    SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
                self.assertEqual(address.lstat(), original)
        saved = self.base / "saved-probe.sock"
        replacement = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(replacement.close)

        def changed(peer, target):
            address.rename(saved)
            replacement.bind(target)
            raise ConnectionRefusedError(SERVER.errno.ECONNREFUSED, "stale")

        with patch.object(socket.socket, "connect", changed):
            with self.assertRaises(FileExistsError):
                SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
        self.assertTrue(stat.S_ISSOCK(address.lstat().st_mode))
        self.assertNotEqual(address.stat().st_ino, original.st_ino)
        self.assertEqual(saved.stat().st_ino, original.st_ino)

    def test_close_only_unlinks_original_bound_inode(self):
        for kind in ("file", "symlink", "socket", "missing"):
            with self.subTest(kind=kind):
                address = self.base / (kind + ".sock")
                server = SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
                self.addCleanup(server.server_close)
                original = address.lstat()
                saved = self.base / (kind + "-original.sock")
                address.rename(saved)
                replacement = None
                if kind == "file":
                    address.write_text("credential")
                elif kind == "symlink":
                    address.symlink_to(saved)
                elif kind == "socket":
                    replacement = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.addCleanup(replacement.close)
                    replacement.bind(str(address))
                    replacement.listen(1)
                info = address.lstat() if kind != "missing" else None
                server.server_close()
                server.server_close()
                self.assertEqual(server.socket.fileno(), -1)
                self.assertEqual(saved.lstat(), original)
                if info is not None:
                    self.assertEqual(address.lstat(), info)
                else:
                    self.assertFalse(address.exists())
                if replacement is not None:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                        client.connect(str(address))
                        peer, _ = replacement.accept()
                        peer.close()

    def test_failed_activation_or_chmod_cleans_own_socket_and_restores_umask(self):
        address = self.base / "failed.sock"
        for operation in ("server_activate", "chmod"):
            target = SERVER.UpdateServer if operation == "server_activate" else Path
            with self.subTest(operation=operation), patch.object(target, operation, side_effect=OSError("failed")):
                previous_umask = os.umask(0o027)
                try:
                    with self.assertRaises(OSError):
                        SERVER.UpdateServer(address, tool=self.tool, state=self.base / "state")
                    self.assertEqual(os.umask(0o027), 0o027)
                finally:
                    os.umask(previous_umask)
            self.assertFalse(address.exists())

    def test_peer_credentials_require_service_uid_and_fail_closed(self):
        peer = Mock(spec=socket.socket, family=socket.AF_UNIX)
        for uid in (os.geteuid(), os.geteuid() + 1):
            with self.subTest(uid=uid):
                peer.getsockopt.return_value = struct.pack("3i", os.getpid(), uid, os.getegid())
                self.assertEqual(SERVER.peer_allowed(peer), uid == os.geteuid())
                peer.getsockopt.assert_called_with(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        peer.getsockopt.return_value = b"short"
        self.assertFalse(SERVER.peer_allowed(peer))
        peer.getsockopt.side_effect = OSError("unavailable")
        self.assertFalse(SERVER.peer_allowed(peer))
        peer.family = socket.AF_INET
        peer.getsockopt.reset_mock()
        self.assertFalse(SERVER.peer_allowed(peer))
        peer.getsockopt.assert_not_called()
        denied = struct.pack("3i", os.getpid(), os.geteuid() + 1, os.getegid())
        with patch.object(socket.socket, "getsockopt", return_value=denied) as credentials:
            for endpoint in ("/version", "/ready", OTA):
                self.rejected(self.request(endpoint), 404)
            credentials.assert_called_with(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        self.assertEqual(self.calls(), [])
        self.no_temporary_files()
        self.assertEqual(self.request("/ready")[0], 200)

    def test_production_bind_and_timeouts_are_fixed_without_environment_configuration(self):
        self.assertEqual(SERVER.ADDRESS, "/run/supervisor/rock5b-ota.sock")
        self.assertEqual(SERVER.HOST, "rock5b-ota")
        self.assertEqual(SERVER.UpdateServer.address_family, socket.AF_UNIX)
        self.assertFalse(hasattr(SERVER, "BIND"))
        self.assertFalse(hasattr(SERVER, "PEERS"))
        self.assertEqual(SERVER.UpdateServer.check_timeout, 20)
        self.assertEqual(SERVER.UpdateServer.prepare_timeout, 1900)
        self.assertEqual(SERVER.MAX_BUNDLE, 4294967296)
        self.assertEqual(SERVER.UpdateServer.__init__.__defaults__, (SERVER.ADDRESS,))
        with patch.dict(os.environ, {"HOST": "0.0.0.0", "PORT": "80", "TOOL": "/tmp/untrusted", "STATE": "/tmp"}), \
                patch.object(SERVER, "UpdateServer") as constructor:
            SERVER.main()
            constructor.assert_called_once_with()
            constructor.return_value.__enter__.return_value.serve_forever.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
