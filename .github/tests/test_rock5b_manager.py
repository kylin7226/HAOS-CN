import asyncio
from contextlib import contextmanager
import hashlib
import importlib
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import stat
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "buildroot-external/package/haos-rock5b-manager"
sys.path.insert(0, str(PACKAGE / "src"))
from haos_manager.auth import Sessions, Throttle, atomic_json, password_record, private_json, verify_password
from haos_manager.cli import listener_config, normalize_listener_config
from haos_manager.metrics import Metrics, history_sample, validate_snapshot
from haos_manager.protocol import close_writer, read_message


class AuthenticationTests(unittest.TestCase):
    def test_password_no_default_and_verification(self):
        for password in ("", "short"):
            with self.assertRaises(ValueError):
                password_record("admin", password)
        record = password_record("admin", "fixture-only-password")
        self.assertTrue(verify_password(record, "admin", "fixture-only-password"))
        self.assertFalse(verify_password(record, "other", "fixture-only-password"))
        self.assertFalse(verify_password(record, "admin", "incorrect"))
        self.assertNotIn("fixture-only-password", json.dumps(record))

    def test_atomic_private_and_symlink_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            previous = os.umask(0o077)
            try:
                atomic_json(path, {"version": 1}, mode=0o640)
            finally:
                os.umask(previous)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            path = Path(directory) / "admin.json"
            atomic_json(path, {"version": 1})
            self.assertEqual(private_json(path), {"version": 1})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            link = Path(directory) / "link"
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                atomic_json(link, {})
            with self.assertRaises(OSError):
                private_json(link)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                private_json(path)

    def test_session_rotation_revocation_absolute_idle(self):
        now = [0]
        sessions = Sessions(clock=lambda: now[0], idle=10, absolute=20)
        old, _ = sessions.create()
        token, _ = sessions.create(old)
        self.assertIsNone(sessions.get(old))
        ticket = sessions.grant(token, "host")
        sessions.revoke(token)
        with self.assertRaises(ValueError):
            sessions.consume(ticket, token)
        token, _ = sessions.create()
        now[0] = 9
        self.assertIsNotNone(sessions.get(token))
        now[0] = 18
        self.assertIsNotNone(sessions.get(token))
        now[0] = 20
        self.assertIsNone(sessions.get(token))
        token, _ = sessions.create()
        now[0] += 10
        self.assertIsNone(sessions.get(token))

    def test_ticket_one_time_bound_and_expiring(self):
        now = [0]
        sessions = Sessions(clock=lambda: now[0])
        token, _ = sessions.create()
        other, _ = sessions.create()
        ticket = sessions.grant(token, "host")
        with self.assertRaises(ValueError):
            sessions.consume(ticket, other)
        ticket = sessions.grant(token, "host")
        self.assertEqual(sessions.consume(ticket, token), "host")
        with self.assertRaises(ValueError):
            sessions.consume(ticket, token)
        ticket = sessions.grant(token, "host")
        now[0] = 31
        with self.assertRaises(ValueError):
            sessions.consume(ticket, token)

    def test_global_login_throttle_bounded(self):
        now = [0]
        throttle = Throttle(clock=lambda: now[0])
        for _ in range(5):
            throttle.check()
            throttle.failed()
        with self.assertRaises(ValueError):
            throttle.check()
        now[0] = 61
        throttle.check()
        self.assertEqual(throttle.failures, [])


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        from haos_manager.webapi import WebAPI
        self.api = WebAPI({"version": 2, "listen": "all", "port": 58765})

    def request(self, **values):
        from types import SimpleNamespace
        return SimpleNamespace(**{"scheme": "http", "host": "192.168.1.3:58765", "headers": {"Origin": "http://192.168.1.3:58765"}, "method": "POST", "cookies": {}, **values})

    def test_http_host_origin_and_wildcard(self):
        self.api.check_request(self.request())
        self.api.check_request(self.request(method="GET", headers={}))
        self.api.check_request(self.request(host="10.0.0.9:58765", headers={"Origin": "http://10.0.0.9:58765"}))
        cases = ({"scheme": "https"}, {"host": "attacker.invalid"}, {"host": "192.168.1.3:58766"},
                 {"host": "admin@192.168.1.3:58765"}, {"host": "192.168.1.3:58765/path"},
                 {"host": "192.168.1.3:58765?query"}, {"host": "192.168.1.3:58765#fragment"},
                 {"host": "192.168.1.3:58765 x"}, {"headers": {}},
                 {"headers": {"Origin": "http://attacker.invalid:58765"}},
                 {"method": "GET", "headers": {"Origin": "http://attacker.invalid:58765"}})
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.api.check_request(self.request(**changes))

    def test_csrf_and_unauthenticated(self):
        with self.assertRaises(ValueError):
            self.api.session(self.request())
        token, entry = self.api.sessions.create()
        with self.assertRaises(ValueError):
            self.api.session(self.request(cookies={"haos_manager_session": token}), csrf=True)
        request = self.request(cookies={"haos_manager_session": token}, headers={"X-CSRF-Token": entry["csrf"]})
        self.assertEqual(self.api.session(request, csrf=True)[0], token)

    def test_listener_defaults_wildcard_http_and_rejects_conflicts(self):
        self.assertEqual(listener_config(), {"version": 2, "listen": "all", "port": 58765})
        self.assertEqual(listener_config(8443)["port"], 8443)
        for port in (80, 1023, 65536, 4357, 8123, True, "8443", None):
            with self.subTest(port=port), self.assertRaises(ValueError):
                listener_config(port)
        v1 = {"version": 1, "interface": "end0", "address": "192.168.1.3", "port": 60000, "networks": ["192.168.1.0/24"]}
        self.assertEqual(normalize_listener_config(v1), {"version": 2, "listen": "all", "port": 60000})
        self.assertEqual(normalize_listener_config({"version": 2, "listen": "all", "port": 60001})["port"], 60001)
        for bad in (None, {}, {"version": 1, "port": 8123}, {"version": 2, "listen": "end0", "port": 58765},
                    {"version": 3, "port": 58765}, {"version": 2, "listen": "all", "port": True}):
            with self.subTest(config=bad), self.assertRaises(ValueError):
                normalize_listener_config(bad)


class MetricsTests(unittest.TestCase):
    def snapshot(self):
        return {"version": 1, "sample_time": time.time(), "metrics": [{"id": "cpu.total", "device": "cpu", "value": 15, "unit": "%", "source": "/proc/stat", "status": "ok", "reason": ""}]}

    def test_nullable_and_protocol_validation(self):
        data = self.snapshot()
        validate_snapshot(data)
        data["metrics"][0].update(value=None, status="warming", reason="等待第二次采样")
        validate_snapshot(data)
        for change in ({"value": 0}, {"value": math.nan, "status": "ok"}, {"status": "other"}):
            bad = self.snapshot()
            bad["metrics"][0].update(status="warming", value=None)
            bad["metrics"][0].update(change)
            with self.assertRaises(ValueError):
                validate_snapshot(bad)
        data = self.snapshot()
        data["version"] = 2
        with self.assertRaises(ValueError):
            validate_snapshot(data)
        data = self.snapshot()
        data["sample_time"] -= 20
        with self.assertRaises(ValueError):
            validate_snapshot(data)

    @staticmethod
    def metric(identity, value=42, unit="%", status="ok", device="fixture-device"):
        return {"id": identity, "device": device, "value": value, "unit": unit,
                "status": status, "source": "fixture-source", "reason": "fixture-reason"}

    def test_history_priority_compact_limit_and_deterministic_order(self):
        data = self.snapshot()
        data["metrics"] = [self.metric(f"thermal.thermal_zone{index:02d}", unit="°C", device="cpu-thermal") for index in range(40)]
        data["metrics"] += [
            self.metric("npu.fdab0000.npu.frequency", 800000000, "Hz"),
            self.metric("npu.core2", 100), self.metric("npu.core1", 12), self.metric("npu.core0", 0),
            self.metric("gpu.fb000000.gpu.load", None, status="unavailable"),
            self.metric("gpu.fb000000.gpu.frequency", 600000000, "Hz"),
            self.metric("memory.used_percent", 37.6), self.metric("cpu.total", 14.2),
            self.metric("cpu.0"), self.metric("memory.used_bytes", 1234, "B"), self.metric("disk.used_percent"),
            *[self.metric(f"thermal.thermal_zone{index}", unit="°C") for index in range(90, 94)],
        ]
        data["info"] = {"thermal_types": {"thermal_zone00": "soc-thermal", "thermal_zone01": "notcpu-thermal",
                                          "thermal_zone90": "cpu-thermal", "thermal_zone91": "GPU-thermal",
                                          "thermal_zone92": "mali-thermal", "thermal_zone93": "npu-thermal"}}
        before = json.loads(json.dumps(data))
        sample = history_sample(data)
        expected = ["cpu.total", "memory.used_percent", "gpu.fb000000.gpu.frequency", "gpu.fb000000.gpu.load",
                    "npu.core0", "npu.core1", "npu.core2", "npu.fdab0000.npu.frequency",
                    *[f"thermal.thermal_zone{index}" for index in range(90, 94)],
                    *[f"thermal.thermal_zone{index:02d}" for index in range(4)]]
        self.assertEqual([metric["id"] for metric in sample["metrics"]], expected)
        self.assertEqual(set(sample), {"sample_time", "metrics"})
        self.assertEqual(sample["sample_time"], data["sample_time"])
        self.assertEqual(len(sample["metrics"]), 16)
        for metric in sample["metrics"]:
            self.assertEqual(set(metric), {"id", "value", "unit", "status"})
        self.assertEqual(data, before)
        data["metrics"].reverse()
        self.assertEqual(history_sample(data), sample)

    def test_history_units_null_status_and_zero_are_preserved(self):
        entries = [self.metric("cpu.total", None, status="warming"),
                   self.metric("memory.used_percent", None, status="unavailable"),
                   self.metric("gpu.fb000000.gpu.frequency", 600000000, "Hz"),
                   self.metric("gpu.fb000000.gpu.load", None, status="unavailable"),
                   self.metric("npu.core0", 0), self.metric("npu.core1", None, status="unavailable"),
                   self.metric("npu.core2", 100), self.metric("npu.fdab0000.npu.frequency", 800000000, "Hz"),
                   self.metric("thermal.thermal_zone1", 46.3, "°C")]
        data = {**self.snapshot(), "metrics": entries}
        validate_snapshot(data)
        result = {item["id"]: item for item in history_sample(data)["metrics"]}
        for metric in entries:
            self.assertEqual(result[metric["id"]], {key: metric[key] for key in ("id", "value", "unit", "status")})
        for status in ("warming", "disabled", "error", "unavailable"):
            for entry in entries:
                entry.update(value=None, status=status)
            validate_snapshot(data)
            self.assertTrue(all(item["value"] is None and item["status"] == status for item in history_sample(data)["metrics"]))
        self.assertEqual(history_sample({"sample_time": 123, "metrics": []}), {"sample_time": 123, "metrics": []})

    def test_history_thermal_identity_requires_explicit_type_metadata(self):
        data = self.snapshot()
        data["metrics"] = [self.metric(f"thermal.thermal_zone{index:02d}", unit="°C") for index in range(20)]
        data["metrics"].append(self.metric("thermal.cpu", unit="°C", device="cpu-thermal"))
        for info in (None, [], {"thermal_types": []}, {"thermal_types": {"cpu": None}}, {"thermal_types": {"cpu": "soc-thermal"}}):
            with self.subTest(info=info):
                data["info"] = info
                self.assertEqual(history_sample(data)["metrics"][0]["id"], "thermal.cpu")
                self.assertEqual(len(history_sample(data)["metrics"]), 16)
        data["info"] = {"thermal_types": {"thermal_zone19": "cpu-thermal"}}
        self.assertEqual(history_sample(data)["metrics"][0]["id"], "thermal.thermal_zone19")

    def test_ttl_history_bound_and_gaps(self):
        metrics = Metrics()
        with patch("haos_manager.metrics.time.time", return_value=12345):
            first = metrics.snapshot()
        self.assertEqual(first["sample_time"], 12345)
        self.assertEqual(first["metrics"], [])
        self.assertEqual(first["status"], "unavailable")
        self.assertTrue(first["reason"])
        metrics.current = self.snapshot()
        metrics.current["info"] = {"thermal_types": {"thermal_zone1": "gpu-thermal"}}
        metrics.received = 100
        good_stamp = metrics.current["sample_time"]
        metrics.history.extend([history_sample(metrics.current), {"sample_time": good_stamp + 2, "metrics": []}])
        with patch("haos_manager.metrics.time.monotonic", return_value=106):
            self.assertEqual(metrics.snapshot()["metrics"][0]["value"], 15)
        with patch("haos_manager.metrics.time.monotonic", return_value=107), patch("haos_manager.metrics.time.time", return_value=good_stamp + 1000) as clock:
            stale = metrics.snapshot()
            clock.assert_not_called()
        self.assertEqual(stale["metrics"], [])
        self.assertEqual(stale["sample_time"], good_stamp)
        self.assertEqual(stale["status"], "unavailable")
        self.assertTrue(stale["reason"])
        self.assertEqual(stale["info"], metrics.current["info"])
        self.assertEqual(stale["history"], list(metrics.history))
        self.assertEqual(stale["history"][-1]["metrics"], [])
        for _ in range(900):
            metrics.history.append({"metrics": []})
        self.assertEqual(len(metrics.history), 450)


class MetricsCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_collector_uses_history_helper_and_two_second_cadence_with_gap(self):
        from unittest.mock import AsyncMock, Mock, call
        data = {"version": 1, "sample_time": time.time(), "metrics": [
            MetricsTests.metric("cpu.total", 15), MetricsTests.metric("npu.core0", 0),
            MetricsTests.metric("npu.core2", 100), MetricsTests.metric("npu.fdab0000.npu.frequency", 800000000, "Hz"),
            MetricsTests.metric("gpu.fb000000.gpu.load", None, status="unavailable")]}
        for response in (data, {"result": data}):
            with self.subTest(envelope="result" in response):
                metrics = Metrics()
                reader = Mock()
                writer = Mock(wait_closed=AsyncMock())
                with patch("haos_manager.metrics.connect", new=AsyncMock(side_effect=[(reader, writer), OSError("fixture offline")])) as connect, \
                        patch("haos_manager.metrics.send_message", new=AsyncMock()) as send, \
                        patch("haos_manager.metrics.read_message", new=AsyncMock(return_value=response)), \
                        patch("haos_manager.metrics.history_sample", wraps=history_sample) as compact, \
                        patch("haos_manager.metrics.time.time", return_value=data["sample_time"] + 2), \
                        patch("haos_manager.metrics.time.monotonic", side_effect=[0, 0.25, 0.5, 2, 3]), \
                        patch("haos_manager.metrics.asyncio.sleep", new=AsyncMock(side_effect=[None, asyncio.CancelledError])) as sleep, \
                        patch("haos_manager.metrics.close_writer", new=AsyncMock()) as close:
                    with self.assertRaises(asyncio.CancelledError):
                        await metrics.collect()
                compact.assert_called_once_with(data)
                self.assertEqual(connect.await_count, 2)
                send.assert_awaited_once_with(writer, {"operation": "snapshot"})
                close.assert_awaited_once_with(writer)
                self.assertEqual(sleep.await_args_list, [call(1.5), call(1)])
                self.assertEqual(metrics.current, data)
                self.assertEqual(list(metrics.history), [history_sample(data), {"sample_time": data["sample_time"] + 2, "metrics": []}])


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_reject_invalid_private_protocol(self):
        for raw in (b"[]\n", b"{}", b"\n"):
            reader = asyncio.StreamReader()
            reader.feed_data(raw)
            reader.feed_eof()
            with self.assertRaises(ValueError):
                await read_message(reader)

    async def test_pty_exit_and_resize_cleanup(self):
        from haos_manager.terminal import Terminal
        from haos_manager.protocol import send_message
        if not Path("/bin/sh").exists():
            self.skipTest("缺少 fixture shell")
        async def handler(reader, writer):
            try:
                await Terminal(["/bin/sh"]).run(reader, writer)
            finally:
                writer.close()
                await writer.wait_closed()
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "terminal.sock")
            server = await asyncio.start_unix_server(handler, path)
            reader, writer = await asyncio.open_unix_connection(path)
            self.assertEqual((await read_message(reader))["type"], "ready")
            await send_message(writer, {"type": "resize", "cols": 120, "rows": 30})
            await send_message(writer, {"type": "input", "data": "printf fixture-terminal-ok; exit\n"})
            output = ""
            while True:
                message = await read_message(reader)
                if message["type"] == "closed":
                    break
                output += message.get("data", "")
            self.assertIn("fixture-terminal-ok", output)
            writer.close()
            await writer.wait_closed()
            server.close()
            await server.wait_closed()
            for _ in range(40):
                if Terminal.active == 0:
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(Terminal.active, 0)


class BrokerTests(unittest.IsolatedAsyncioTestCase):
    async def test_pty_ping_input_and_reap(self):
        from haos_manager.terminal import Terminal
        from haos_manager.protocol import send_message
        if not Path("/bin/sh").exists() or not Path("/bin/cat").exists():
            self.skipTest("缺少 fixture shell")

        async def handler(reader, writer):
            try:
                await Terminal(["/bin/sh", "-c", "stty -echo; cat"]).run(reader, writer)
            finally:
                writer.close()
                await writer.wait_closed()

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "terminal.sock")
            server = await asyncio.start_unix_server(handler, path)
            reader, writer = await asyncio.open_unix_connection(path)
            self.assertEqual((await read_message(reader))["type"], "ready")
            await send_message(writer, {"type": "ping"})
            self.assertEqual((await read_message(reader))["type"], "pong")
            await send_message(writer, {"type": "input", "data": "abc\n"})
            output = ""
            while "abc" not in output:
                message = await read_message(reader)
                output += message.get("data", "")
            self.assertEqual(output.count("abc"), 1)
            await send_message(writer, {"type": "input", "data": "\u0004"})
            while (await read_message(reader))["type"] != "closed":
                pass
            writer.close()
            await writer.wait_closed()
            server.close()
            await server.wait_closed()
            for _ in range(40):
                if Terminal.active == 0:
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(Terminal.active, 0)

    async def test_terminal_persistent_session_lifecycle(self):
        from haos_manager.broker import Broker
        from haos_manager.protocol import rpc, send_message
        if not Path("/bin/sh").exists():
            self.skipTest("缺少 fixture shell")

        class Operations:
            async def dispatch(self, operation, params):
                return {"ok": False, "reason": "fixture"}

        async def read_until(reader, needle, timeout=8):
            text = ""
            deadline = time.monotonic() + timeout
            while needle not in text:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.fail(f"等待终端输出超时: {needle!r}; 已收到 {text!r}")
                message = await read_message(reader, timeout=max(0.1, remaining))
                if message.get("type") == "output":
                    text += message.get("data", "")
                elif message.get("type") in ("error", "closed"):
                    self.fail(f"终端提前结束: {message!r}; 已收到 {text!r}")
            return text

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            atomic_json(root / "admin.json", password_record("admin", "fixture-only-password"))
            broker = Broker(root, os.geteuid(), Operations(), fixture=True)
            path = str(root / "broker.sock")
            task = asyncio.create_task(broker.start(path))
            writers = []
            try:
                for _ in range(100):
                    if broker.server:
                        break
                    await asyncio.sleep(0.01)

                async def call(operation, params=None):
                    return await rpc(path, operation, params, uid=os.geteuid())

                async def open_terminal(ticket):
                    reader, writer = await asyncio.open_unix_connection(path)
                    writers.append(writer)
                    await send_message(writer, {"operation": "terminal.open", "params": {"ticket": ticket}})
                    first = await read_message(reader)
                    return reader, writer, first

                async def attach(owner, session=None):
                    params = {"owner": owner, "confirm": True}
                    if session is None:
                        params["target"] = "host"
                    else:
                        params["session"] = session
                    grant = await call("terminal.grant", params)
                    reader, writer, first = await open_terminal(grant["ticket"])
                    self.assertEqual(first["type"], "ready", first)
                    return reader, writer, first

                owner, other = "owner-a", "owner-b"
                reader, writer, ready = await attach(owner)
                session_id = ready["session"]
                self.assertEqual(ready["target"], "host")
                self.assertEqual(ready["title"], "宿主（root）")
                self.assertEqual(ready["attached"], 1)
                command = (
                    "export TERMINAL_PERSIST_MARKER=kept; "
                    "printf 'ENV:%s:%s:%s:%s:%s:%s\\n' \"$USER\" \"$LOGNAME\" \"$SHELL\" \"$PWD\" \"$TERM\" \"$COLORTERM\"; "
                    "printf 'SIZE:'; stty size\n"
                )
                await send_message(writer, {"type": "input", "data": command})
                output = await read_until(reader, "SIZE:24 80")
                self.assertRegex(output, r"ENV:root:root:/bin/sh:[^\r\n]+:xterm-256color:truecolor")

                writer.close()
                await writer.wait_closed()
                listed = await call("terminal.list", {"owner": owner})
                for _ in range(100):
                    listed = await call("terminal.list", {"owner": owner})
                    if listed["sessions"] and listed["sessions"][0]["attached"] == 0:
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(len(listed["sessions"]), 1)
                self.assertEqual(listed["sessions"][0]["id"], session_id)
                self.assertTrue(listed["sessions"][0]["alive"])

                reader, writer, ready = await attach(owner, session_id)
                self.assertEqual(ready["session"], session_id)
                await send_message(writer, {"type": "input", "data": "printf 'PERSIST:%s\\n' \"$TERMINAL_PERSIST_MARKER\"\n"})
                await read_until(reader, "PERSIST:kept")

                renamed = await call("terminal.rename", {"owner": owner, "session": session_id, "title": "构建日志"})
                self.assertEqual(renamed, {"title": "构建日志"})
                with self.assertRaisesRegex(ValueError, "会话名称"):
                    await call("terminal.rename", {"owner": owner, "session": session_id, "title": " "})
                listed = await call("terminal.list", {"owner": owner})
                self.assertEqual(listed["sessions"][0]["title"], "构建日志")
                self.assertEqual(listed["sessions"][0]["attached"], 1)

                self.assertEqual(await call("terminal.list", {"owner": other}), {"sessions": []})
                with self.assertRaisesRegex(ValueError, "不存在或已结束"):
                    await call("terminal.grant", {"owner": other, "session": session_id, "confirm": True})
                with self.assertRaisesRegex(ValueError, "不存在或已结束"):
                    await call("terminal.close", {"owner": other, "session": session_id})

                other_reader, other_writer, other_ready = await attach(other)
                self.assertNotEqual(other_ready["session"], session_id)
                with self.assertRaisesRegex(ValueError, "终端身份无效"):
                    await call("terminal.grant", {"target": "host", "confirm": True})
                from haos_manager import terminal as terminal_module
                original_limit = terminal_module.TerminalManager.MAX_SESSIONS
                terminal_module.TerminalManager.MAX_SESSIONS = 2
                try:
                    with self.assertRaisesRegex(ValueError, "上限"):
                        await call("terminal.grant", {"owner": owner, "target": "host", "confirm": True})
                finally:
                    terminal_module.TerminalManager.MAX_SESSIONS = original_limit

                async def read_closed(stream):
                    while True:
                        message = await read_message(stream, timeout=5)
                        if message.get("type") == "closed":
                            return message

                self.assertEqual(await call("terminal.close", {"owner": owner, "session": session_id}), {"closed": True})
                closed = await read_closed(reader)
                self.assertIn("用户关闭会话", closed["reason"])
                writer.close()
                await writer.wait_closed()
                self.assertEqual(await call("terminal.list", {"owner": owner}), {"sessions": []})

                self.assertEqual(await call("terminal.close_owner", {"owner": other}), {"closed": True})
                closed = await read_closed(other_reader)
                other_writer.close()
                await other_writer.wait_closed()
                self.assertEqual(await call("terminal.list", {"owner": other}), {"sessions": []})

                text = (root / "audit.jsonl").read_text()
                events = [(json.loads(line)["operation"], json.loads(line)["success"]) for line in text.splitlines()]
                self.assertIn(("terminal.open", True), events)
                self.assertIn(("terminal.rename", True), events)
                self.assertIn(("terminal.close", True), events)
            finally:
                for writer in writers:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_terminal_manager_idle_expiry_closed_reap_and_owner_isolation(self):
        from haos_manager.terminal import TerminalManager, TerminalRefused
        if not Path("/bin/sh").exists():
            self.skipTest("缺少 fixture shell")
        manager = TerminalManager()
        manager.IDLE_SECONDS = 0.05
        session = await manager.create(["/bin/sh", "-c", "cat"], "owner", "host", "宿主")
        try:
            self.assertEqual([item["id"] for item in await manager.list("owner")], [session.id])
            self.assertEqual(await manager.list("other"), [])
            with self.assertRaises(TerminalRefused) as refused:
                await session.attach(object(), object(), "other")
            self.assertEqual(refused.exception.code, "session")
            with self.assertRaises(TerminalRefused) as refused:
                manager.rename(session.id, "other", "x")
            self.assertEqual(refused.exception.code, "session_missing")
            session.last_activity = time.time() - 1
            await manager.expire()
            self.assertTrue(session.closed)
            self.assertIn("空闲", session.exit_reason)
            self.assertEqual(await manager.list("owner"), [])
            self.assertNotIn(session.id, manager.sessions)

            first = await manager.create(["/bin/sh", "-c", "cat"], "owner", "host", "一")
            second = await manager.create(["/bin/sh", "-c", "cat"], "owner", "host", "二")
            original_limit = manager.MAX_SESSIONS
            manager.MAX_SESSIONS = 2
            try:
                with self.assertRaises(TerminalRefused) as refused:
                    await manager.create(["/bin/sh", "-c", "cat"], "owner", "host", "三")
            finally:
                manager.MAX_SESSIONS = original_limit
            self.assertEqual(refused.exception.code, "limit")
            await first.close()
            await manager.expire()
            self.assertNotIn(first.id, manager.sessions)
            await manager.close_all()
            self.assertEqual(manager.sessions, {})
        finally:
            await manager.close_all()

    async def test_terminal_ws_bridge_streams_and_detaches_session(self):
        from types import SimpleNamespace
        import haos_manager.webapi as webapi_module
        from haos_manager.protocol import send_message
        from haos_manager.webapi import WebAPI, COOKIE
        connections = []

        async def broker(reader, writer):
            connections.append(1)
            try:
                request = await read_message(reader)
                self.assertEqual(request["operation"], "terminal.open")
                await send_message(writer, {"type": "ready", "session": "s1", "target": "host", "title": "宿主", "created": 1.0, "attached": len(connections)})
                while True:
                    message = await read_message(reader)
                    kind = message.get("type")
                    if kind == "input":
                        await send_message(writer, {"type": "output", "data": message["data"]})
                    elif kind == "ping":
                        await send_message(writer, {"type": "pong"})
                    elif kind == "detach":
                        return
            except (ValueError, OSError):
                pass
            finally:
                writer.close()

        class Socket:
            def __init__(self, frames):
                self.frames, self.sent, self.closed = frames, [], False

            async def prepare(self, request):
                pass

            async def receive(self):
                return self.frame(await self.frames.get())

            async def send_json(self, data):
                self.sent.append(data)

            async def close(self, **kwargs):
                self.closed = True

            def __aiter__(self):
                return self

            async def __anext__(self):
                item = await self.frames.get()
                if item is None:
                    raise StopAsyncIteration
                return self.frame(item)

            @staticmethod
            def frame(item):
                return SimpleNamespace(type=1, data=json.dumps(item))

        async def wait_until(condition):
            for _ in range(100):
                if condition():
                    return True
                await asyncio.sleep(0.02)
            return condition()

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "broker.sock")
            server = await asyncio.start_unix_server(broker, path)
            api = WebAPI({"version": 2, "listen": "all", "port": 58765})
            token, _ = api.sessions.create()
            ticket = api.sessions.grant(token, "host")
            api.terminal_grants[ticket] = {"session": token, "broker": "broker-ticket", "expires": time.monotonic() + 30}
            request = SimpleNamespace(host="127.0.0.1:58765", headers={"Origin": "http://127.0.0.1:58765"}, query_string="", cookies={COOKIE: token})
            frames = asyncio.Queue()
            await frames.put({"ticket": ticket})
            socket = Socket(frames)
            module = SimpleNamespace(web=SimpleNamespace(WebSocketResponse=lambda **kwargs: socket), WSMsgType=SimpleNamespace(TEXT=1))
            try:
                with patch.object(webapi_module, "connect", lambda _path: asyncio.open_unix_connection(path)), \
                        patch.dict(sys.modules, {"aiohttp": module}):
                    task = asyncio.create_task(api.terminal(request))
                    self.assertTrue(await wait_until(lambda: len(socket.sent) >= 2))
                    self.assertEqual(socket.sent[0]["type"], "attached")
                    self.assertEqual(socket.sent[1]["type"], "ready")
                    self.assertEqual(socket.sent[1]["session"], "s1")
                    await frames.put({"type": "input", "data": "abc"})
                    self.assertTrue(await wait_until(lambda: any(item.get("data") == "abc" for item in socket.sent)))
                    await frames.put(None)
                    await asyncio.wait_for(task, 5)
                    self.assertTrue(socket.closed)
                    self.assertTrue(await wait_until(lambda: api.sockets == {}))
                    self.assertEqual(len(connections), 1)

                    reconnect = api.sessions.grant(token, "host")
                    api.terminal_grants[reconnect] = {"session": token, "broker": "broker-ticket-2", "expires": time.monotonic() + 30}
                    frames = asyncio.Queue()
                    await frames.put({"ticket": reconnect})
                    socket = Socket(frames)
                    module = SimpleNamespace(web=SimpleNamespace(WebSocketResponse=lambda **kwargs: socket), WSMsgType=SimpleNamespace(TEXT=1))
                    with patch.dict(sys.modules, {"aiohttp": module}):
                        task = asyncio.create_task(api.terminal(request))
                        self.assertTrue(await wait_until(lambda: len(socket.sent) >= 2))
                        self.assertEqual(socket.sent[1]["session"], "s1")
                        await frames.put(None)
                        await asyncio.wait_for(task, 5)
                    self.assertEqual(len(connections), 2)
                    self.assertEqual(api.terminal_grants, {})
            finally:
                server.close()
                await server.wait_closed()

    async def test_terminal_refusal_sends_reason_frame_before_closing(self):
        from types import SimpleNamespace
        from haos_manager.webapi import WebAPI, COOKIE
        api = WebAPI({"version": 2, "listen": "all", "port": 58765})
        token, _ = api.sessions.create()
        request = SimpleNamespace(host="127.0.0.1:58765", headers={"Origin": "http://127.0.0.1:58765"}, query_string="", cookies={COOKIE: token})

        class Socket:
            def __init__(self):
                self.sent, self.closed = [], False

            async def prepare(self, request):
                pass

            async def receive(self):
                return SimpleNamespace(type=1, data=json.dumps({"ticket": "unknown-ticket"}))

            async def send_json(self, data):
                self.sent.append(data)

            async def close(self, **kwargs):
                self.closed = True

        socket = Socket()
        module = SimpleNamespace(web=SimpleNamespace(WebSocketResponse=lambda **kwargs: socket), WSMsgType=SimpleNamespace(TEXT=1))
        with patch.dict(sys.modules, {"aiohttp": module}):
            await asyncio.wait_for(api.terminal(request), 5)
        self.assertEqual(socket.sent[-1]["code"], "ticket")
        self.assertIn("终端授权已失效", socket.sent[-1]["error"])
        self.assertTrue(socket.closed)
        self.assertEqual(api.sockets, {})

    async def test_auth_terminal_grant_and_audit_no_secrets(self):
        from haos_manager.broker import Broker
        from haos_manager.protocol import rpc
        class Operations:
            async def dispatch(self, operation, params):
                return {"status": "readonly", "reason": "fixture"}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            atomic_json(root / "admin.json", password_record("admin", "fixture-only-password"))
            broker = Broker(root, os.geteuid(), Operations(), fixture=True)
            path = str(root / "broker.sock")
            task = asyncio.create_task(broker.start(path))
            try:
                for _ in range(100):
                    if broker.server:
                        break
                    await asyncio.sleep(0.01)
                async def call(operation, params=None):
                    return await rpc(path, operation, params, uid=os.geteuid())
                self.assertTrue((await call("bootstrap"))["initialized"])
                with self.assertRaises(ValueError):
                    await call("auth.login", {"username": "admin", "password": "incorrect"})
                self.assertTrue((await call("auth.login", {"username": "admin", "password": "fixture-only-password"}))["authenticated"])
                with self.assertRaises(ValueError):
                    await call("terminal.open", {"ticket": "forged"})
                with self.assertRaises(ValueError):
                    await call("terminal.grant", {"target": "host", "confirm": False})
                with self.assertRaisesRegex(ValueError, "终端身份无效"):
                    await call("terminal.grant", {"target": "host", "confirm": True})
                owner = "a" * 64
                grant = await call("terminal.grant", {"target": "host", "confirm": True, "owner": owner})
                self.assertIn("ticket", grant)
                self.assertEqual(await call("terminal.list", {"owner": owner}), {"sessions": []})
                with self.assertRaisesRegex(ValueError, "终端会话不存在"):
                    await call("terminal.rename", {"owner": owner, "session": "missing", "title": "x"})
                with self.assertRaisesRegex(ValueError, "终端会话不存在"):
                    await call("terminal.close", {"owner": owner, "session": "missing"})
                self.assertEqual(await call("terminal.close_owner", {"owner": owner}), {"closed": True})
                container = "a" * 64
                with self.assertRaisesRegex(ValueError, "容器不存在或信息不可读"):
                    await call("terminal.grant", {"target": container, "confirm": True, "owner": owner})
                result = await call("config.apply", {"password": "must-not-be-logged"})
                await asyncio.gather(*list(broker.tasks.runners))
                finished = await call("tasks.read", {"id": result["task"]["id"]})
                self.assertEqual(finished["status"], "failure")
                self.assertEqual(finished["result"]["status"], "readonly")
                check = await call("ota.check")
                self.assertIn("task", check)
                await asyncio.gather(*list(broker.tasks.runners))
                self.assertEqual((await call("tasks.read", {"id": check["task"]["id"]}))["status"], "failure")
                text = (root / "audit.jsonl").read_text()
                self.assertNotIn("must-not-be-logged", text)
                self.assertNotIn("fixture-only-password", text)
                self.assertNotIn(grant["ticket"], text)
                events = [(json.loads(line)["operation"], json.loads(line)["success"]) for line in text.splitlines()]
                self.assertIn(("auth.login", True), events)
                self.assertIn(("auth.login", False), events)
                self.assertIn(("terminal.grant", True), events)
                self.assertIn(("terminal.grant", False), events)
                with self.assertRaises(ValueError):
                    await call("arbitrary.shell", {"command": "rm"})
                with self.assertRaises(ValueError):
                    await call([], {})
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_stale_owned_socket_is_replaced_but_regular_file_rejected(self):
        import socket
        from haos_manager.broker import Broker
        class Operations:
            async def dispatch(self, operation, params):
                return {"ok": True}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            atomic_json(root / "admin.json", password_record("admin", "fixture-only-password"))
            path = root / "broker.sock"
            stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stale.bind(str(path))
            stale.close()
            self.assertTrue(stat.S_ISSOCK(path.lstat().st_mode))
            broker = Broker(root, os.geteuid(), Operations(), fixture=True)
            task = asyncio.create_task(broker.start(str(path)))
            try:
                for _ in range(100):
                    if broker.server:
                        break
                    await asyncio.sleep(0.01)
                self.assertTrue(stat.S_ISSOCK(path.lstat().st_mode))
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            path.unlink(missing_ok=True)
            path.write_text("not a socket")
            broker = Broker(root, os.geteuid(), Operations(), fixture=True)
            with self.assertRaisesRegex(ValueError, "socket"):
                await broker.start(str(path))
            self.assertEqual(path.read_text(), "not a socket")

    async def test_broker_handle_swallows_broken_pipe_when_peer_vanishes(self):
        import socket
        from unittest.mock import AsyncMock, Mock
        from haos_manager.broker import Broker
        class Operations:
            async def dispatch(self, operation, params):
                return {"ok": True}
        with tempfile.TemporaryDirectory() as directory:
            broker = Broker(Path(directory), os.geteuid(), Operations(), fixture=True)
            peer, mine = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            writer = Mock(get_extra_info=lambda name: peer,
                          wait_closed=AsyncMock(side_effect=BrokenPipeError(32, "Broken pipe")))
            writer.write = Mock()
            writer.drain = AsyncMock()
            reader = asyncio.StreamReader()
            reader.feed_eof()
            # 终端对端已消失：协议帧不完整 + 关闭时断管，处理器必须安静收尾而不是抛出未处理异常。
            await broker.handle(reader, writer)
            self.assertEqual(broker.clients, 0)
            writer.close.assert_called_once_with()
            writer.wait_closed.assert_awaited_once_with()
            mine.close()
            peer.close()

    async def test_close_writer_bounds_hung_wait_closed_and_aborts_transport(self):
        from unittest.mock import AsyncMock, Mock
        writer = Mock()
        async def hang():
            await asyncio.sleep(30)
        writer.wait_closed = AsyncMock(side_effect=hang)
        writer.transport = Mock(abort=Mock())
        start = time.monotonic()
        await close_writer(writer, timeout=0.05)
        self.assertLess(time.monotonic() - start, 1)
        writer.close.assert_called_once_with()
        writer.transport.abort.assert_called_once_with()

    async def test_broker_handle_releases_client_when_wait_closed_hangs(self):
        import socket
        from functools import partial
        from unittest.mock import AsyncMock, Mock
        from haos_manager.broker import Broker
        class Operations:
            async def dispatch(self, operation, params):
                return {"ok": True}
        with tempfile.TemporaryDirectory() as directory:
            broker = Broker(Path(directory), os.geteuid(), Operations(), fixture=True)
            peer, mine = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            async def hang():
                await asyncio.sleep(30)
            writer = Mock(get_extra_info=lambda name: peer,
                          wait_closed=AsyncMock(side_effect=hang))
            writer.write = Mock()
            writer.drain = AsyncMock()
            writer.transport = Mock(abort=Mock())
            reader = asyncio.StreamReader()
            reader.feed_eof()
            with patch("haos_manager.broker.close_writer", new=partial(close_writer, timeout=0.05)):
                await asyncio.wait_for(broker.handle(reader, writer), 3)
            self.assertEqual(broker.clients, 0)
            writer.transport.abort.assert_called_once_with()
            mine.close()
            peer.close()


    async def test_recent_audit_is_bounded_redacted_and_exposed_in_snapshot(self):
        from haos_manager.broker import Broker
        from haos_manager.protocol import rpc

        class Operations:
            async def dispatch(self, operation, params):
                return {"host": {}, "settings": {"version": "0.1.0"}}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            broker = Broker(root, os.geteuid(), Operations(), fixture=True)
            path = str(root / "broker.sock")
            task = asyncio.create_task(broker.start(path))
            try:
                for _ in range(100):
                    if broker.server:
                        break
                    await asyncio.sleep(0.01)

                async def call(operation, params=None):
                    return await rpc(path, operation, params, uid=os.geteuid())

                for index in range(60):
                    broker.audit(f"op{index}", index % 2 == 0)
                recent = broker.recent_audit()
                self.assertEqual(len(recent), 50)
                self.assertEqual(recent[0]["operation"], "op10")
                self.assertEqual(recent[-1]["operation"], "op59")
                self.assertEqual(recent[-1]["status"], "failure")
                for record in recent:
                    self.assertEqual(set(record), {"time", "operation", "status", "target", "reason"})
                snapshot = await call("snapshot")
                self.assertEqual(snapshot["settings"]["audit"], recent)
                self.assertNotIn("password", json.dumps(snapshot))
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


class TaskTests(unittest.IsolatedAsyncioTestCase):
    async def test_background_failure_and_restart_unknown_without_replay(self):
        from haos_manager.tasks import Tasks
        with tempfile.TemporaryDirectory() as directory:
            tasks = Tasks(directory, lambda op, success: None)
            async def operation():
                return {"status": "changed", "secret": "not-persisted"}
            entry = tasks.submit("config.apply", operation)
            self.assertEqual(entry["status"], "submitted")
            await asyncio.gather(*list(tasks.runners))
            self.assertEqual(tasks.get(entry["id"])["status"], "success")
            self.assertNotIn("not-persisted", (Path(directory) / "tasks.json").read_text())
            async def fail():
                raise ValueError("private-sensitive-error")
            entry = tasks.submit("container.rebuild", fail)
            await asyncio.gather(*list(tasks.runners))
            self.assertEqual(tasks.get(entry["id"])["status"], "failure")
            self.assertNotIn("private-sensitive-error", (Path(directory) / "tasks.json").read_text())
            atomic_json(Path(directory) / "tasks.json", {"version": 1, "tasks": [{"id": "previous", "operation": "container.rebuild", "status": "running", "time": 0, "reason": ""}]})
            restored = Tasks(directory, lambda op, success: None)
            self.assertEqual(restored.get("previous")["status"], "unknown")
            self.assertEqual(len(restored.runners), 0)

    async def test_rejected_result_and_audit_failure_do_not_lie(self):
        from haos_manager.tasks import Tasks
        with tempfile.TemporaryDirectory() as directory:
            def audit(operation, success):
                raise OSError("audit unavailable")
            tasks = Tasks(directory, audit)
            async def changed():
                return {"ok": True, "status": "changed"}
            entry = tasks.submit("config.apply", changed)
            await asyncio.gather(*list(tasks.runners))
            self.assertEqual(tasks.get(entry["id"])["status"], "success")
            self.assertIn("audit_warning", tasks.get(entry["id"]))
            async def rejected():
                return {"ok": False, "disabled": True, "reason": "not supported"}
            entry = tasks.submit("config.apply", rejected)
            await asyncio.gather(*list(tasks.runners))
            self.assertEqual(tasks.get(entry["id"])["status"], "failure")

    async def test_unexpected_exception_and_malformed_result_do_not_stay_running(self):
        from haos_manager.tasks import Tasks
        with tempfile.TemporaryDirectory() as directory:
            audits = []
            tasks = Tasks(directory, lambda op, success: audits.append((op, success)))
            async def crash():
                raise RuntimeError("private-unexpected-detail")
            entry = tasks.submit("config.apply", crash)
            await asyncio.gather(*list(tasks.runners))
            self.assertEqual(tasks.get(entry["id"])["status"], "unknown")
            self.assertNotIn("private-unexpected-detail", (Path(directory) / "tasks.json").read_text())
            async def malformed():
                return ["not", "a", "dict"]
            entry = tasks.submit("container.rebuild", malformed)
            await asyncio.gather(*list(tasks.runners))
            self.assertEqual(tasks.get(entry["id"])["status"], "unknown")
            self.assertEqual(audits, [("config.apply", False), ("container.rebuild", False)])


class WebSessionResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_committed_ssh_disable_revokes_all_web_sessions(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        from haos_manager.webapi import WebAPI, COOKIE
        api = WebAPI({})
        token, entry = api.sessions.create()
        other, _ = api.sessions.create()
        request = SimpleNamespace(cookies={COOKIE: token}, headers={"X-CSRF-Token": entry["csrf"]},
                                  content_type="application/json",
                                  json=AsyncMock(return_value={"operation": "ssh.confirm_disable", "params": {}}))
        response = SimpleNamespace(del_cookie=Mock())
        aiohttp = SimpleNamespace(web=SimpleNamespace(json_response=lambda data, status=200: response))

        async def spy(operation, params=None):
            return {"ok": True, "status": "committed"} if operation == "ssh.confirm_disable" else {"closed": True}

        api.call = spy
        with patch.dict(sys.modules, {"aiohttp": aiohttp}):
            result = await api.action(request)
        self.assertIs(result, response)
        self.assertNotIn(token, api.sessions.entries)
        self.assertNotIn(other, api.sessions.entries)
        response.del_cookie.assert_called_once_with(COOKIE, path="/")

    async def test_socket_capacity_is_reserved_before_handshake_await(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from haos_manager.terminal import TerminalManager
        from haos_manager.webapi import WebAPI, COOKIE
        prepared = asyncio.Event()

        class Socket:
            async def prepare(self, request):
                await prepared.wait()

            async def receive(self):
                raise ValueError("fixture rejects missing grant")

            send_json = AsyncMock()
            close = AsyncMock()

        api = WebAPI({"version": 2, "listen": "all", "port": 58765})
        token, _ = api.sessions.create()
        request = SimpleNamespace(host="127.0.0.1:58765", headers={"Origin": "http://127.0.0.1:58765"}, query_string="", cookies={COOKIE: token})
        module = SimpleNamespace(web=SimpleNamespace(WebSocketResponse=lambda **kwargs: Socket()), WSMsgType=SimpleNamespace(TEXT=1))
        import haos_manager.webapi as webapi_module
        limit = webapi_module.TERMINAL_SOCKET_LIMIT
        self.assertGreaterEqual(limit, TerminalManager.MAX_SESSIONS)
        with patch.dict(sys.modules, {"aiohttp": module}):
            tasks = [asyncio.create_task(api.terminal(request)) for _ in range(limit)]
            try:
                await asyncio.sleep(0)
                self.assertEqual(sum(len(items) for items in api.sockets.values()), limit)
                with self.assertRaisesRegex(ValueError, "数量"):
                    await api.terminal(request)
            finally:
                prepared.set()
                await asyncio.gather(*tasks)
            self.assertEqual(api.sockets, {})

    async def test_expired_session_is_401_but_csrf_rejection_is_403(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from haos_manager.webapi import WebAPI, COOKIE
        application = Mock()
        web = SimpleNamespace(
            middleware=lambda handler: handler,
            Application=Mock(return_value=application),
            json_response=lambda data, status=200: SimpleNamespace(data=data, status=status, headers={}))
        api = WebAPI({})
        api.check_request = lambda request: None
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            api.application()
            boundary = web.Application.call_args.kwargs["middlewares"][0]
            request = SimpleNamespace(cookies={}, headers={})

            async def handler(request):
                api.session(request, csrf=True)
                raise AssertionError("unauthorized request reached handler")

            response = await boundary(request, handler)
            self.assertEqual(response.status, 401)
            token, _ = api.sessions.create()
            request.cookies = {COOKIE: token}
            request.headers = {"X-CSRF-Token": "invalid"}
            self.assertEqual((await boundary(request, handler)).status, 403)


    async def test_terminal_grant_reserves_local_ticket_first_and_rolls_back(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        from haos_manager.webapi import WebAPI, COOKIE
        api = WebAPI({})
        token, entry = api.sessions.create()
        request = SimpleNamespace(cookies={COOKIE: token}, headers={"X-CSRF-Token": entry["csrf"]},
                                  content_type="application/json",
                                  json=AsyncMock(return_value={"target": "host", "confirm": False, "password": "must-not-forward"}))
        web = SimpleNamespace(json_response=lambda data, status=200: SimpleNamespace(data=data, status=status))
        aiohttp = SimpleNamespace(web=web)

        calls = []

        async def spy(operation, params=None):
            calls.append((operation, params))
            return {"ticket": "broker-ticket"}

        api.call = spy
        api.sessions.grant = Mock(side_effect=ValueError("授权会话无效或数量超限"))
        with patch.dict(sys.modules, {"aiohttp": aiohttp}):
            response = await api.terminal_grant(request)
        self.assertEqual(response.status, 400)
        self.assertEqual(response.data["error"], "授权会话无效或数量超限")
        self.assertEqual(calls, [])  # local grant failed -> broker never issued a ticket
        self.assertEqual(api.terminal_grants, {})

        api.sessions.grant = Sessions.grant.__get__(api.sessions)

        async def failing(operation, params=None):
            raise ValueError("broker unavailable")

        api.call = failing
        with patch.dict(sys.modules, {"aiohttp": aiohttp}):
            response = await api.terminal_grant(request)
        self.assertEqual(response.status, 400)
        self.assertEqual(response.data["error"], "broker unavailable")
        self.assertEqual(api.sessions.tickets, {})  # broker failed -> local ticket rolled back
        self.assertEqual(api.terminal_grants, {})

        async def offline(operation, params=None):
            raise OSError("broker offline")

        api.call = offline
        with patch.dict(sys.modules, {"aiohttp": aiohttp}):
            response = await api.terminal_grant(request)
        self.assertEqual(response.status, 503)
        self.assertIn("维护服务不可用", response.data["error"])
        self.assertEqual(api.sessions.tickets, {})
        self.assertEqual(api.terminal_grants, {})

        api.call = spy
        with patch.dict(sys.modules, {"aiohttp": aiohttp}):
            response = await api.terminal_grant(request)
        first_ticket = response.data["ticket"]
        self.assertEqual(len(api.sessions.tickets), 1)
        self.assertEqual(len(api.terminal_grants), 1)
        self.assertEqual(first_ticket, next(iter(api.terminal_grants)))
        self.assertEqual(api.terminal_grants[first_ticket]["broker"], "broker-ticket")
        # The browser never re-enter a password: the grant carries only the target plus the server-side confirmation.
        self.assertEqual(calls, [("terminal.grant", {"target": "host", "confirm": True, "owner": api.owner(token)})])

        calls.clear()
        request.json = AsyncMock(return_value={"session": "s" * 16, "target": "host", "confirm": True})
        with patch.dict(sys.modules, {"aiohttp": aiohttp}):
            response = await api.terminal_grant(request)
        second_ticket = response.data["ticket"]
        self.assertNotEqual(second_ticket, first_ticket)
        self.assertEqual(api.terminal_grants[second_ticket]["broker"], "broker-ticket")
        self.assertEqual(calls, [("terminal.grant", {"target": "host", "confirm": True, "owner": api.owner(token), "session": "s" * 16})])

    async def test_content_security_policy_names_websocket_origin_only_for_valid_host(self):
        from types import SimpleNamespace
        from haos_manager.webapi import WebAPI
        api = WebAPI({"port": 58765})
        self.assertIn("connect-src 'self' ws://192.168.199.229:58765;", api.content_security_policy(SimpleNamespace(host="192.168.199.229:58765")))
        self.assertIn("connect-src 'self' ws://[fe80::1]:58765;", api.content_security_policy(SimpleNamespace(host="[fe80::1]:58765")))
        for host in ("192.168.199.229:8080", "bad host:58765", "evil;x:58765"):
            self.assertIn("connect-src 'self';", api.content_security_policy(SimpleNamespace(host=host)))
        policy = api.content_security_policy(SimpleNamespace(host="192.168.199.229:58765"))
        # xterm injects runtime <style> elements for font size and ANSI colours.
        self.assertIn("style-src-elem 'self' 'unsafe-inline';", policy)
        self.assertIn("style-src-attr 'unsafe-inline';", policy)

    async def test_revoke_without_cookie_keeps_existing_sessions(self):
        from unittest.mock import AsyncMock
        from haos_manager.webapi import WebAPI
        api = WebAPI({})
        token, _ = api.sessions.create()
        api.call = AsyncMock(side_effect=AssertionError("broker must not be called without a cookie"))
        await api.revoke(None)
        self.assertIsNotNone(api.sessions.get(token))


class CliPasswordTests(unittest.TestCase):
    def test_passwd_verifies_old_updates_record_and_rejects_bad_input(self):
        from haos_manager import cli
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "private").mkdir()
            atomic_json(root / "private/admin.json", password_record("admin", "old-password-123"))
            with patch.object(cli, "ROOT", root), \
                    patch.object(cli.getpass, "getpass", side_effect=["old-password-123", "new-password-456", "new-password-456"]):
                cli.change_password()
            updated = private_json(root / "private/admin.json")
            self.assertTrue(verify_password(updated, "admin", "new-password-456"))
            self.assertFalse(verify_password(updated, "admin", "old-password-123"))
            with patch.object(cli, "ROOT", root), \
                    patch.object(cli.getpass, "getpass", side_effect=["wrong-password-xx", "new-password-789", "new-password-789"]):
                with self.assertRaises(ValueError):
                    cli.change_password()
            self.assertTrue(verify_password(private_json(root / "private/admin.json"), "admin", "new-password-456"))
            with patch.object(cli, "ROOT", root), \
                    patch.object(cli.getpass, "getpass", side_effect=["new-password-456", "new-password-456", "new-password-456"]):
                with self.assertRaises(ValueError):
                    cli.change_password()


class CliInitializationTests(unittest.TestCase):
    def test_first_boot_auto_initializes_defaults_and_listener_dropin(self):
        from haos_manager import cli
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "haos-manager"

            def prepare(user):
                (root / "private").mkdir(parents=True)
                (root / "web").mkdir(parents=True)

            previous = os.umask(0o077)
            try:
                with patch.object(cli, "ROOT", root), patch.object(cli, "dependencies"), \
                        patch.object(cli.pwd, "getpwnam", return_value=type("User", (), {"pw_gid": 123})()), \
                        patch.object(cli, "_prepare_directories", side_effect=prepare), \
                        patch.object(cli.os, "chown"), patch.object(cli, "restore_listener") as restore:
                    config = cli.ensure_initialized()
            finally:
                os.umask(previous)
            self.assertEqual(config, {"version": 2, "listen": "all", "port": 58765})
            self.assertEqual(json.loads((root / "web/config.json").read_text()), config)
            self.assertEqual((root / "web/config.json").stat().st_mode & 0o777, 0o640)
            self.assertTrue(verify_password(private_json(root / "private/admin.json"), "admin", "HaosP@ssw0rd"))
            restore.assert_called_once_with(config)

    def test_existing_v1_listener_migrates_to_wildcard_http_without_touching_account(self):
        from haos_manager import cli
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "haos-manager"
            (root / "private").mkdir(parents=True)
            (root / "web").mkdir(parents=True)
            v1 = {"version": 1, "interface": "end0", "address": "192.168.1.3", "port": 60000, "networks": ["192.168.1.0/24"]}
            (root / "web/config.json").write_text(json.dumps(v1))
            atomic_json(root / "private/admin.json", password_record("kylin", "existing-password-123"))
            with patch.object(cli, "ROOT", root), patch.object(cli, "dependencies"), \
                    patch.object(cli.pwd, "getpwnam", return_value=type("User", (), {"pw_gid": 123})()), \
                    patch.object(cli.os, "chown"), patch.object(cli, "restore_listener") as restore:
                config = cli.ensure_initialized()
            self.assertEqual(config, {"version": 2, "listen": "all", "port": 60000})
            self.assertEqual(json.loads((root / "web/config.json").read_text()), config)
            self.assertTrue(verify_password(private_json(root / "private/admin.json"), "kylin", "existing-password-123"))
            restore.assert_called_once_with(config)

    def test_partial_or_symlinked_manager_state_is_rejected(self):
        from haos_manager import cli
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "haos-manager"
            (root / "private").mkdir(parents=True)
            (root / "web").mkdir(parents=True)
            atomic_json(root / "private/admin.json", password_record("admin", "existing-password-123"))
            with patch.object(cli, "ROOT", root), patch.object(cli, "dependencies"), \
                    patch.object(cli.pwd, "getpwnam", return_value=type("User", (), {"pw_gid": 123})()):
                with self.assertRaisesRegex(ValueError, "初始化状态不完整"):
                    cli.ensure_initialized()
            (root / "web/config.json").symlink_to(root / "web/missing.json")
            with patch.object(cli, "ROOT", root), patch.object(cli, "dependencies"), \
                    patch.object(cli.pwd, "getpwnam", return_value=type("User", (), {"pw_gid": 123})()):
                with self.assertRaisesRegex(ValueError, "符号链接"):
                    cli.ensure_initialized()


class RuntimeDependencyTests(unittest.TestCase):
    def test_dependency_check_rejects_non_aarch64_before_io_or_import(self):
        from haos_manager import cli
        from types import SimpleNamespace
        for machine in ("x86_64", "armv7l", "arm64"):
            with self.subTest(machine=machine), patch.object(cli.sys, "version_info", (3, 12, 16)), patch.object(cli.os, "uname", return_value=SimpleNamespace(machine=machine)), patch.object(cli.Path, "read_text", side_effect=AssertionError("must not read installed locks")) as read, patch.object(cli.importlib, "import_module", side_effect=AssertionError("must not import aiohttp")) as load:
                with self.assertRaisesRegex(ValueError, "运行环境"):
                    cli.dependencies()
                read.assert_not_called()
                load.assert_not_called()

    def test_dependency_check_rejects_wrong_python_before_io_or_import(self):
        from haos_manager import cli
        from types import SimpleNamespace
        for version in ((3, 11, 15), (3, 12, 14), (3, 13, 0)):
            with self.subTest(version=version), patch.object(cli.sys, "version_info", version), patch.object(cli.os, "uname", return_value=SimpleNamespace(machine="aarch64")), patch.object(cli.Path, "read_text", side_effect=AssertionError("must not read installed locks")) as read, patch.object(cli.importlib, "import_module", side_effect=AssertionError("must not import aiohttp")) as load:
                with self.assertRaisesRegex(ValueError, "运行环境"):
                    cli.dependencies()
                read.assert_not_called()
                load.assert_not_called()


class ManagerArtifactAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("manager_artifact_audit", ROOT / ".github/scripts/audit-rock5b-manager.py")
        cls.audit_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.audit_module)

    @staticmethod
    def elf(machine=183, extension=False, interpreter=False):
        data = bytearray(120)
        data[:16] = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
        struct.pack_into("<HHIQQQIHHHHHH", data, 16, 3 if extension else 2, machine, 1, 0, 64, 0, 0, 64, 56, 1, 0, 0, 0)
        struct.pack_into("<IIQQQQQQ", data, 64, 3 if interpreter else 1, 5, 0, 0, 0, len(data), len(data), 4096)
        return bytes(data)

    @staticmethod
    def put(root, relative, data, mode=0o644):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)
        return path

    @contextmanager
    def fixture(self):
        with tempfile.TemporaryDirectory(prefix="manager-audit-fixture-") as directory:
            root = Path(directory) / "source"
            target = Path(directory) / "target"
            package = root / "buildroot-external/package/haos-rock5b-manager"
            for source in (PACKAGE / "src/haos_manager").glob("*.py"):
                self.put(package, "src/haos_manager/" + source.name, source.read_bytes())
                self.put(target, "usr/lib/haos-manager/haos_manager/" + source.name, source.read_bytes())
            for name in ("index.html", "app.js", "keygen.js", "style.css", "favicon.svg",
                         "terminal.html", "terminal.js", "terminal.css", "terminal-client.js"):
                data = (PACKAGE / "assets" / name).read_bytes()
                self.put(package, "assets/" + name, data)
                self.put(target, "usr/share/haos-manager/" + name, data)
            for source_relative, target_relative, mode in [
                ("sbin/haos-manager", "usr/sbin/haos-manager", 0o755),
                ("tmpfiles.d/haos-manager.conf", "usr/lib/tmpfiles.d/haos-manager.conf", 0o644),
                *[("systemd/" + name, "usr/lib/systemd/system/" + name, 0o644) for name in self.audit_module.REQUIRED_UNITS],
                ("systemd/dropbear.service.d/10-haos-manager.conf",
                 "usr/lib/systemd/system/dropbear.service.d/10-haos-manager.conf", 0o644),
            ]:
                data = (PACKAGE / source_relative).read_bytes()
                self.put(package, source_relative, data, mode)
                self.put(target, target_relative, data, mode)
            for name in ("broker", "metrics", "restore"):
                path = target / "usr/lib/systemd/system/multi-user.target.wants" / f"haos-manager-{name}.service"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(f"../haos-manager-{name}.service")
            path = target / "usr/lib/systemd/system/sockets.target.wants/haos-manager.socket"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to("../haos-manager.socket")
            for name in ("haos-manager-docker-conf.service", "etc-docker-daemon.json.mount"):
                path = target / "usr/lib/systemd/system/haos-bind.target.wants" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(f"../{name}")
            self.put(target, "etc/passwd", b"haos-manager:x:123:123:fixture:/:/sbin/nologin\n")
            self.put(target, "etc/shadow", b"haos-manager:!:0:0:99999:7:::\n")
            self.put(target, "usr/bin/rkmon-export", self.elf(), 0o755)
            deps = root / "buildroot-external/package/haos-manager-deps"
            locks = {name: json.loads((ROOT / "buildroot-external/package/haos-manager-deps" / name).read_bytes()) for name in ("python.lock.json", "build.lock.json", "assets.lock.json")}
            private = target / "usr/lib/haos-manager-python"
            for item in locks["python.lock.json"]["packages"]:
                name, version = item["name"], item["version"]
                self.put(private, f"{name}-{version}.dist-info/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode())
                entry = "typing_extensions.py" if name == "typing_extensions" else name + "/__init__.py"
                self.put(private, entry, b"# isolated package fixture\n")
                if name == "attrs":
                    self.put(private, "attr/__init__.py", b"# isolated attrs implementation\n")
                for module in item.get("native_modules", []):
                    self.put(private, module + ".cpython-312-aarch64-linux-gnu.so", self.elf(extension=True))
            for item in locks["assets.lock.json"]["packages"]:
                prefix = self.audit_module.VENDOR_ASSETS[item["name"]][1]
                item["asset_sha256"] = {}
                for name in item["assets"]:
                    data = ("synthetic vendor fixture " + name).encode()
                    self.put(target, "usr/share/haos-manager/vendor/" + name, data)
                    item["asset_sha256"][name] = hashlib.sha256(data).hexdigest()
                data = ("synthetic license fixture " + prefix).encode()
                self.put(target, f"usr/share/haos-manager/vendor/licenses/{prefix}-LICENSE", data)
                item["license_files"]["LICENSE"] = hashlib.sha256(data).hexdigest()
            for name, lock in locks.items():
                data = json.dumps(lock).encode()
                self.put(deps, name, data)
                self.put(target, "usr/share/haos-manager/dependencies/" + name, data)
            with patch.object(self.audit_module, "ROOT", root):
                yield root, target

    def test_complete_isolated_target_passes_without_runtime_import(self):
        with self.fixture() as (_, target), patch.object(importlib, "import_module", side_effect=AssertionError("no runtime import")):
            result = self.audit_module.audit(target)
            self.assertEqual(result["aiohttp"], "3.14.5")
            self.assertEqual(result["exporter_sha256"], hashlib.sha256(self.elf()).hexdigest())
            self.assertEqual(result["hardware"], "not board verified")

    def test_unsafe_web_assets_and_unregistered_vendor_entries_rejected(self):
        cases = [
            ("assets/index.html", b'<script>alert(1)</script>', "外部资源、内联脚本或内联事件"),
            ("assets/index.html", b'<a href="https://evil.invalid/">x</a>', "外部资源、内联脚本或内联事件"),
            ("assets/index.html", b'<button onclick="alert(1)">x</button>', "外部资源、内联脚本或内联事件"),
            ("assets/index.html", b'<div style="color:red">x</div>', "外部资源、内联脚本或内联事件"),
            ("assets/app.js", b'\neval("x");\n', "动态执行或危险 DOM 写入"),
            ("assets/app.js", b'\ndocument.body.innerHTML = "x";\n', "动态执行或危险 DOM 写入"),
            ("assets/keygen.js", b'\neval("x");\n', "动态执行或危险 DOM 写入"),
            ("assets/keygen.js", b'\nimport("evil");\n', "动态执行或危险 DOM 写入"),
            ("assets/terminal.html", b'<script>alert(1)</script>', "外部资源、内联脚本或内联事件"),
            ("assets/terminal.html", b'<button onclick="alert(1)">x</button>', "外部资源、内联脚本或内联事件"),
            ("assets/terminal.js", b'\neval("x");\n', "动态执行或危险 DOM 写入"),
            ("assets/terminal-client.js", b'\ndocument.body.innerHTML = "x";\n', "动态执行或危险 DOM 写入"),
            ("assets/terminal.css", b'\n@import url("https://evil.invalid/x.css");\n', "样式存在外部资源引用"),
            ("assets/style.css", b'\n@import url("https://evil.invalid/x.css");\n', "样式存在外部资源引用"),
        ]
        for relative, payload, pattern in cases:
            with self.subTest(relative=relative, payload=payload), self.fixture() as (root, target):
                package = root / "buildroot-external/package/haos-rock5b-manager"
                if relative.startswith("assets/"):
                    name = relative.split("/", 1)[1]
                    if payload.startswith(b"\n"):
                        for base in (package / relative, target / "usr/share/haos-manager" / name):
                            base.write_bytes(base.read_bytes() + payload)
                    else:
                        self.put(package, relative, payload)
                        self.put(target, "usr/share/haos-manager/" + name, payload)
                with self.assertRaisesRegex(ValueError, pattern):
                    self.audit_module.audit(target)
        for operation in ("extra-file", "extra-dir", "hidden-file"):
            with self.subTest(operation=operation), self.fixture() as (_, target):
                vendor = target / "usr/share/haos-manager/vendor"
                if operation == "extra-file":
                    self.put(vendor, "extra.js", b"unexpected")
                elif operation == "extra-dir":
                    (vendor / "extra").mkdir()
                else:
                    self.put(vendor, ".hidden", b"unexpected")
                with self.assertRaisesRegex(ValueError, "未登记"):
                    self.audit_module.audit(target)

    def test_missing_source_module_and_empty_glob_are_rejected(self):
        for name in ("broker.py", "cli.py", None):
            with self.subTest(name=name), self.fixture() as (root, target):
                source = root / "buildroot-external/package/haos-rock5b-manager/src/haos_manager"
                if name:
                    (source / name).unlink()
                else:
                    shutil.rmtree(source)
                with self.assertRaisesRegex(ValueError, "源模块必要清单"):
                    self.audit_module.audit(target)

    def test_every_required_target_module_is_compared(self):
        for name in self.audit_module.REQUIRED_MODULES:
            with self.subTest(name=name), self.fixture() as (_, target):
                (target / "usr/lib/haos-manager/haos_manager" / name).write_bytes(b"tampered\n")
                with self.assertRaisesRegex(ValueError, "文件不匹配"):
                    self.audit_module.audit(target)

    def test_cli_and_tmpfiles_missing_modified_or_symlink_rejected(self):
        for relative in ("usr/sbin/haos-manager", "usr/lib/tmpfiles.d/haos-manager.conf"):
            for operation in ("missing", "modified", "symlink"):
                with self.subTest(relative=relative, operation=operation), self.fixture() as (root, target):
                    path = target / relative
                    original = path.read_bytes()
                    if operation == "modified":
                        path.write_bytes(b"tampered\n")
                    else:
                        path.unlink()
                        if operation == "symlink":
                            outside = self.put(root, "outside-fixture", original, 0o755)
                            path.symlink_to(outside)
                    with self.assertRaises(ValueError):
                        self.audit_module.audit(target)

    def test_cli_source_and_target_must_be_executable(self):
        for location in ("source", "target"):
            with self.subTest(location=location), self.fixture() as (root, target):
                if location == "source":
                    path = root / "buildroot-external/package/haos-rock5b-manager/sbin/haos-manager"
                else:
                    path = target / "usr/sbin/haos-manager"
                path.chmod(0o644)
                with self.assertRaisesRegex(ValueError, "执行权限"):
                    self.audit_module.audit(target)

    def test_fixed_dependency_locks_missing_modified_or_symlink_rejected(self):
        for name in ("python.lock.json", "build.lock.json", "assets.lock.json"):
            for operation in ("missing", "modified", "symlink"):
                with self.subTest(name=name, operation=operation), self.fixture() as (root, target):
                    path = target / "usr/share/haos-manager/dependencies" / name
                    if operation == "modified":
                        path.write_bytes(path.read_bytes() + b"\n")
                    else:
                        path.unlink()
                        if operation == "symlink":
                            path.symlink_to(root / "buildroot-external/package/haos-manager-deps" / name)
                    with self.assertRaises(ValueError):
                        self.audit_module.audit(target)

    def test_all_ten_private_packages_require_metadata_version_and_module(self):
        for name, version in self.audit_module.PYTHON_VERSIONS.items():
            for operation in ("missing", "version", "module"):
                with self.subTest(name=name, operation=operation), self.fixture() as (_, target):
                    private = target / "usr/lib/haos-manager-python"
                    metadata = private / f"{name}-{version}.dist-info/METADATA"
                    if operation == "missing":
                        metadata.unlink()
                    elif operation == "version":
                        metadata.write_text(f"Name: {name}\nVersion: 0.0.0\n")
                    else:
                        entry = "typing_extensions.py" if name == "typing_extensions" else name + "/__init__.py"
                        (private / entry).unlink()
                    with self.assertRaises(ValueError):
                        self.audit_module.audit(target)

    def test_metadata_only_or_duplicate_distribution_rejected(self):
        for operation in ("metadata-only", "duplicate", "extra"):
            with self.subTest(operation=operation), self.fixture() as (_, target):
                private = target / "usr/lib/haos-manager-python"
                if operation == "metadata-only":
                    for path in list(private.iterdir()):
                        if not path.name.endswith(".dist-info"):
                            shutil.rmtree(path) if path.is_dir() else path.unlink()
                else:
                    name = "aiohttp" if operation == "duplicate" else "unexpected"
                    self.put(private, name + "-0.0.0.dist-info/METADATA", f"Name: {name}\nVersion: 0.0.0\n".encode())
                with self.assertRaises(ValueError):
                    self.audit_module.audit(target)

    def test_every_native_module_mandatory_and_cpython312_aarch64(self):
        for modules in self.audit_module.NATIVE_MODULES.values():
            for module in modules:
                for operation in ("missing", "abi", "architecture-tag", "machine", "text", "duplicate"):
                    with self.subTest(module=module, operation=operation), self.fixture() as (_, target):
                        path = target / "usr/lib/haos-manager-python" / (module + ".cpython-312-aarch64-linux-gnu.so")
                        if operation == "missing":
                            path.unlink()
                        elif operation == "abi":
                            path.rename(path.with_name(path.name.replace("cpython-312", "cpython-311")))
                        elif operation == "architecture-tag":
                            path.rename(path.with_name(path.name.replace("aarch64", "x86_64")))
                        elif operation == "duplicate":
                            path.with_name(path.name.replace("aarch64-linux-gnu", "other-target")).write_bytes(self.elf(extension=True))
                        else:
                            path.write_bytes(self.elf(machine=62, extension=True) if operation == "machine" else b"not ELF")
                        with self.assertRaises(ValueError):
                            self.audit_module.audit(target)

    def test_private_runtime_external_file_or_directory_symlinks_rejected(self):
        for relative in ("aiohttp/__init__.py", "aiohttp-3.14.5.dist-info/METADATA", "aiohttp/_http_parser.cpython-312-aarch64-linux-gnu.so", "aiohttp", ""):
            with self.subTest(relative=relative), self.fixture() as (root, target):
                path = target / "usr/lib/haos-manager-python" / relative
                outside = root / "outside-python-fixture"
                path.rename(outside)
                path.symlink_to(outside, target_is_directory=outside.is_dir())
                with self.assertRaisesRegex(ValueError, "符号链接"):
                    self.audit_module.audit(target)

    def test_all_private_packages_cannot_be_installed_globally(self):
        paths = ["usr/lib/python3.12/site-packages/" + name + suffix for name in [*self.audit_module.PYTHON_VERSIONS, "attr"] for suffix in ("", ".py", "-0.0.0.dist-info")]
        paths += ["usr/lib/python3.12/dist-packages/yarl-1.25.1.dist-info", "usr/local/lib/python3.12/site-packages/typing_extensions.py"]
        for relative in paths:
            with self.subTest(relative=relative), self.fixture() as (_, target):
                self.put(target, relative, b"global fixture")
                with self.assertRaisesRegex(ValueError, "全局 Python"):
                    self.audit_module.audit(target)
        with self.fixture() as (root, target):
            path = target / "usr/lib/python3.12/site-packages/aiohttp"
            path.parent.mkdir(parents=True)
            path.symlink_to(self.put(root, "outside-global-fixture", b"never imported"))
            with self.assertRaisesRegex(ValueError, "全局 Python"):
                self.audit_module.audit(target)

    def test_each_vendor_bundle_and_license_missing_modified_or_symlink_rejected(self):
        names = [name for _, _, assets in self.audit_module.VENDOR_ASSETS.values() for name in assets]
        names += ["licenses/xterm-LICENSE", "licenses/addon-fit-LICENSE", "licenses/tweetnacl-LICENSE"]
        for name in names:
            for operation in ("missing", "modified", "symlink"):
                with self.subTest(name=name, operation=operation), self.fixture() as (root, target):
                    path = target / "usr/share/haos-manager/vendor" / name
                    if operation == "modified":
                        path.write_bytes(b"tampered")
                    else:
                        data = path.read_bytes()
                        path.unlink()
                        if operation == "symlink":
                            path.symlink_to(self.put(root, "outside-vendor-fixture", data))
                    with self.assertRaises(ValueError):
                        self.audit_module.audit(target)

    def test_empty_or_weakened_dependency_lock_rejected_even_if_copied(self):
        cases = (("python.lock.json", "packages"), ("python.lock.json", "native_modules"), ("assets.lock.json", "packages"), ("assets.lock.json", "asset_sha256"), ("assets.lock.json", "assets"), ("assets.lock.json", "license_files"))
        for name, key in cases:
            with self.subTest(name=name, key=key), self.fixture() as (root, target):
                source = root / "buildroot-external/package/haos-manager-deps" / name
                lock = json.loads(source.read_bytes())
                if key == "packages":
                    lock[key] = []
                else:
                    lock["packages"][0][key] = {} if key in ("asset_sha256", "license_files") else []
                data = json.dumps(lock).encode()
                source.write_bytes(data)
                (target / "usr/share/haos-manager/dependencies" / name).write_bytes(data)
                with self.assertRaises(ValueError):
                    self.audit_module.audit(target)

    def test_exporter_invalid_elf_interpreter_and_program_header_bounds(self):
        def corrupt(offset, fmt, value):
            data = bytearray(self.elf())
            struct.pack_into(fmt, data, offset, value)
            return bytes(data)
        cases = {
            "short": self.elf()[:63], "machine": self.elf(machine=62),
            "interpreter": self.elf(interpreter=True), "offset": corrupt(32, "<Q", 121),
            "offset-overflow": corrupt(32, "<Q", 2**64 - 1), "table-overlap": corrupt(32, "<Q", 1),
            "entry-size": corrupt(54, "<H", 4), "zero-size": corrupt(54, "<H", 0),
            "count": corrupt(56, "<H", 2), "zero-count": corrupt(56, "<H", 0),
            "extended-count": corrupt(56, "<H", 0xffff),
            "two-entries-truncated": corrupt(56, "<H", 2) + b"\x01\x00\x00\x00",
            "table-truncated": self.elf()[:-1], "segment-offset": corrupt(72, "<Q", 121),
            "segment-size": corrupt(96, "<Q", 121),
        }
        for name, data in cases.items():
            with self.subTest(name=name), self.fixture() as (_, target):
                (target / "usr/bin/rkmon-export").write_bytes(data)
                with self.assertRaises(ValueError):
                    self.audit_module.audit(target)

    def test_native_program_header_truncation_rejected(self):
        with self.fixture() as (_, target):
            path = target / "usr/lib/haos-manager-python/aiohttp/_http_parser.cpython-312-aarch64-linux-gnu.so"
            path.write_bytes(self.elf(extension=True)[:-1])
            with self.assertRaisesRegex(ValueError, "program header"):
                self.audit_module.audit(target)

    def test_service_templates_and_enable_links_remain_required(self):
        for name in self.audit_module.REQUIRED_UNITS:
            with self.subTest(name=name), self.fixture() as (_, target):
                (target / "usr/lib/systemd/system" / name).write_bytes(b"[Unit]\nRequires=docker.service\n")
                with self.assertRaisesRegex(ValueError, "文件不匹配"):
                    self.audit_module.audit(target)
        for relative in ("multi-user.target.wants/haos-manager-broker.service", "multi-user.target.wants/haos-manager-metrics.service", "multi-user.target.wants/haos-manager-restore.service", "sockets.target.wants/haos-manager.socket", "haos-bind.target.wants/haos-manager-docker-conf.service", "haos-bind.target.wants/etc-docker-daemon.json.mount"):
            with self.subTest(relative=relative), self.fixture() as (_, target):
                path = target / "usr/lib/systemd/system" / relative
                path.unlink()
                path.symlink_to("../other.service")
                with self.assertRaisesRegex(ValueError, "启用链接"):
                    self.audit_module.audit(target)

    def test_fake_users_locked_and_no_image_credentials(self):
        cases = {
            "etc/passwd": b"haos-manager:x:0:0:fixture:/:/bin/sh\n",
            "etc/shadow": b"haos-manager:unlocked:0:0:99999:7:::\n",
            "mnt/data/haos-manager/private/admin.json": b"{}",
            "mnt/data/haos-manager/web/config.json": b"{}",
        }
        for relative, data in cases.items():
            with self.subTest(relative=relative), self.fixture() as (_, target):
                self.put(target, relative, data)
                with self.assertRaises(ValueError):
                    self.audit_module.audit(target)

    def test_users_come_from_buildroot_users_table(self):
        with self.fixture() as (_, target):
            users_table = target.parent / "full_users_table.txt"
            users_table.write_text("root -1 root -1 * /root /bin/sh - root\n"
                                   "haos-manager -1 haos-manager -1 * - /sbin/nologin - Host manager\n")
            (target / "etc/passwd").write_bytes(b"root:x:0:0:root:/root:/bin/sh\n")
            (target / "etc/shadow").write_bytes(b"root:!:0:0:99999:7:::\n")
            result = self.audit_module.audit(target, users_table)
            self.assertEqual(result["manager"], "0.1.0")
        invalid_tables = {
            "missing": "root -1 root -1 * /root /bin/sh - root\n",
            "root uid": "haos-manager 0 haos-manager 0 * - /sbin/nologin - Host manager\n",
            "shell": "haos-manager -1 haos-manager -1 * - /bin/sh - Host manager\n",
            "unlocked": "haos-manager -1 haos-manager -1 =password - /sbin/nologin - Host manager\n",
        }
        for name, table in invalid_tables.items():
            with self.subTest(case=name), self.fixture() as (_, target):
                (target.parent / "full_users_table.txt").write_text(table)
                with self.assertRaisesRegex(ValueError, "专用非 root 用户"):
                    self.audit_module.audit(target, target.parent / "full_users_table.txt")

    @contextmanager
    def disabled_fixture(self):
        with tempfile.TemporaryDirectory(prefix="manager-disabled-fixture-") as directory:
            root = Path(directory) / "source"
            target = Path(directory) / "target"
            (root / "buildroot-external/board/radxa/rock5b/rootfs-overlay").mkdir(parents=True)
            self.put(target, "etc/passwd", b"root:x:0:0:root:/root:/bin/sh\n")
            self.put(target, "etc/shadow", b"root:!:0:0:99999:7:::\n")
            with patch.object(self.audit_module, "ROOT", root):
                yield root, target

    def test_disabled_target_without_residue_passes(self):
        with self.disabled_fixture() as (_, target):
            result = self.audit_module.audit(target)
            self.assertEqual(result["manager"], "disabled")
            self.assertEqual(result["residue"], "none")

    def test_disabled_target_with_any_residue_rejected(self):
        cases = [*self.audit_module.MANAGER_RESIDUE,
                 "usr/lib/systemd/system/haos-manager.service",
                 "usr/lib/systemd/system/multi-user.target.wants/haos-manager-broker.service",
                 "usr/lib/systemd/system/sockets.target.wants/haos-manager.socket"]
        for relative in cases:
            with self.subTest(relative=relative), self.disabled_fixture() as (_, target):
                self.put(target, relative, b"addon residue\n")
                with self.assertRaisesRegex(ValueError, "残留"):
                    self.audit_module.audit(target)
        for name in ("etc/passwd", "etc/shadow"):
            with self.subTest(user=name), self.disabled_fixture() as (_, target):
                path = target / name
                path.write_bytes(path.read_bytes() + b"haos-manager:x:123:123:fixture:/:/sbin/nologin\n")
                with self.assertRaisesRegex(ValueError, "专用用户"):
                    self.audit_module.audit(target)

    def test_disabled_target_checks_buildroot_users_table(self):
        with self.disabled_fixture() as (_, target):
            users_table = target.parent / "full_users_table.txt"
            users_table.write_text("root -1 root -1 * /root /bin/sh - root\n")
            self.assertEqual(self.audit_module.audit(target, users_table)["manager"], "disabled")
        with self.disabled_fixture() as (_, target):
            users_table = target.parent / "full_users_table.txt"
            users_table.write_text("root -1 root -1 * /root /bin/sh - root\n"
                                   "haos-manager -1 haos-manager -1 * - /sbin/nologin - Host manager\n")
            with self.assertRaisesRegex(ValueError, "专用用户"):
                self.audit_module.audit(target, users_table)

    def test_partial_install_is_not_treated_as_disabled(self):
        with self.fixture() as (_, target):
            shutil.rmtree(target / "usr/lib/haos-manager/haos_manager")
            with self.assertRaisesRegex(ValueError, "残留"):
                self.audit_module.audit(target)

    def test_overlay_manager_artifacts_rejected_even_when_enabled(self):
        for relative in ("usr/lib/systemd/system/haos-manager.service", "usr/sbin/haos-manager"):
            with self.subTest(relative=relative), self.fixture() as (root, target):
                self.put(root / "buildroot-external/board/radxa/rock5b/rootfs-overlay", relative, b"[Unit]\n")
                with self.assertRaisesRegex(ValueError, "overlay"):
                    self.audit_module.audit(target)


class DemoTests(unittest.TestCase):
    def setUp(self):
        import http.client
        from http.server import ThreadingHTTPServer
        import threading
        from haos_manager import demo
        self.client_type = http.client.HTTPConnection
        ready = threading.Event()
        self.server = None

        def factory(address, handler):
            self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            ready.set()
            return self.server

        self.server_patch = patch.object(demo, "ThreadingHTTPServer", factory)
        self.server_patch.start()
        self.addCleanup(self.server_patch.stop)
        self.worker = threading.Thread(target=demo.serve, args=(8765,), daemon=True)
        self.worker.start()
        self.assertTrue(ready.wait(2), "fixture server did not start")
        self.addCleanup(self.stop_server)
        self.csrf = self.request("GET", "/api/bootstrap")[1]["csrf"]

    def stop_server(self):
        self.server.shutdown()
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())

    def request(self, method, path, data=None, headers=None):
        client = self.client_type("127.0.0.1", self.server.server_port, timeout=5)
        values = {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"}
        if data is not None:
            values.update({"Content-Type": "application/json", "X-CSRF-Token": self.csrf})
        values.update(headers or {})
        try:
            client.request(method, path, json.dumps(data) if data is not None else None, values)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def action(self, operation, params):
        return self.request("POST", "/api/action", {"operation": operation, "params": params})

    def test_favicon_asset_served_same_origin(self):
        client = self.client_type("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request("GET", "/favicon.svg", headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"})
            response = client.getresponse()
            body = response.read()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "image/svg+xml")
            self.assertIn(b"<svg", body)
        finally:
            client.close()

    def test_public_metrics_requires_valid_token_and_serves_same_payload(self):
        self.assertEqual(self.request("GET", "/api/public/metrics")[0], 403)
        self.assertEqual(self.request("GET", "/api/public/metrics?token=wrong")[0], 403)
        code, data = self.request("GET", "/api/public/metrics?token=fixture-metrics-token")
        self.assertEqual(code, 200)
        _, authed = self.request("GET", "/api/metrics")
        self.assertEqual(set(data), set(authed))
        self.assertEqual([m["id"] for m in data["metrics"]], [m["id"] for m in authed["metrics"]])

    def test_boundary_and_compact_trend_contract(self):
        self.assertEqual(self.request("GET", "/api/state", headers={"Host": "localhost:8765"})[0], 403)
        self.assertEqual(self.action("logs.read", {"source": "host"})[0], 200)
        self.assertEqual(self.request("POST", "/api/action", {"operation": "snapshot"}, {"X-CSRF-Token": "invalid"})[0], 403)
        code, metrics = self.request("GET", "/api/metrics")
        self.assertEqual(code, 200)
        self.assertEqual(len(metrics["history"]), 31)
        self.assertEqual(set(metrics["history"][0]["metrics"][0]), {"id", "value", "unit", "status"})
        gpu_load = next(item for item in metrics["metrics"] if item["id"] == "gpu.fb000000.gpu.load")
        self.assertIsNone(gpu_load["value"])

    def test_exporter_shaped_dynamic_identities_three_cores_and_units(self):
        code, data = self.request("GET", "/api/metrics")
        self.assertEqual(code, 200)
        validate_snapshot(data)
        metrics = {item["id"]: item for item in data["metrics"]}
        self.assertEqual(data["info"]["thermal_types"], {"thermal_zone1": "cpu-thermal", "thermal_zone2": "gpu-thermal", "thermal_zone3": "npu-thermal"})
        for zone in data["info"]["thermal_types"]:
            self.assertEqual(metrics["thermal." + zone]["unit"], "°C")
            self.assertEqual(metrics["thermal." + zone]["device"], zone)
        self.assertNotIn("thermal.cpu", metrics)
        self.assertEqual([metrics[f"npu.core{core}"]["value"] for core in range(3)], [0, 12, 100])
        for core in range(3):
            self.assertEqual(metrics[f"npu.core{core}"]["unit"], "%")
            self.assertEqual(metrics[f"npu.core{core}"]["status"], "ok")
        for kind, device, frequency, driver in (("gpu", "fb000000.gpu", 600000000, "panthor"), ("npu", "fdab0000.npu", 800000000, "rknpu")):
            item = metrics[f"{kind}.{device}.frequency"]
            self.assertEqual((item["device"], item["value"], item["unit"]), (device, frequency, "Hz"))
            self.assertEqual(item["source"], f"/sys/class/devfreq/{device}/cur_freq")
            self.assertEqual(data["info"]["devfreq_drivers"][device], driver)
        self.assertEqual(data["info"]["drm_drivers"]["renderD157"], "panthor")
        self.assertNotIn("renderD128", data["info"]["drm_drivers"])
        self.assertNotIn("gpu.load", metrics)
        self.assertTrue(all("非实机采样" in item["reason"] for item in metrics.values()))
        self.assertNotIn("version", data["info"])

    def test_synthetic_history_uses_helper_varies_and_preserves_null_zero_saturation_gap(self):
        with patch("haos_manager.demo.history_sample", wraps=history_sample) as compact:
            _, data = self.request("GET", "/api/metrics")
        history = data["history"]
        self.assertEqual(compact.call_count, 31)
        self.assertEqual(len(history), 31)
        self.assertEqual([row["sample_time"] for row in history], [data["sample_time"] - 2 * index for index in range(30, -1, -1)])
        self.assertEqual([index for index, row in enumerate(history) if not row["metrics"]], [15])
        self.assertEqual(history[-1], history_sample(data))
        cpu_values, core1_values = set(), set()
        for row in history:
            self.assertLessEqual(len(row["metrics"]), 16)
            for item in row["metrics"]:
                self.assertEqual(set(item), {"id", "value", "unit", "status"})
            if not row["metrics"]:
                continue
            values = {item["id"]: item for item in row["metrics"]}
            self.assertEqual(values["npu.core0"]["value"], 0)
            self.assertEqual(values["npu.core2"]["value"], 100)
            self.assertEqual(values["npu.core2"]["status"], "ok")
            self.assertIsNone(values["gpu.fb000000.gpu.load"]["value"])
            self.assertEqual(values["gpu.fb000000.gpu.load"]["status"], "unavailable")
            self.assertEqual(values["gpu.fb000000.gpu.frequency"]["unit"], "Hz")
            self.assertEqual(values["npu.fdab0000.npu.frequency"]["unit"], "Hz")
            cpu_values.add(values["cpu.total"]["value"])
            core1_values.add(values["npu.core1"]["value"])
        self.assertGreater(len(cpu_values), 1)
        self.assertGreater(len(core1_values), 1)

    def test_metrics_offline_partial_recovered_keep_operations_normal(self):
        from haos_manager import demo
        original_dispatch = demo.Operations.dispatch
        dispatched = []

        async def dispatch(instance, operation, params):
            result = await original_dispatch(instance, operation, params)
            if operation == "demo.scenario":
                dispatched.append((params["name"], instance._scenario))
            return result

        with patch.object(demo.Operations, "dispatch", new=dispatch):
            for name in ("metrics-offline", "npu-partial", "metrics-recovered"):
                self.assertEqual(self.action("demo.scenario", {"name": "docker-offline"})[0], 200)
                code, response = self.action("demo.scenario", {"name": name})
                self.assertEqual(code, 200)
                self.assertEqual(response["result"]["scenario"], name)
                self.assertEqual(dispatched[-1], ("normal", "normal"))
                code, state = self.request("GET", "/api/state")
                self.assertEqual(code, 200)
                self.assertEqual(state["scenario"], name)
                services = {item["id"]: item for item in state["services"]}
                self.assertEqual(services["docker"]["status"], "running")
                self.assertEqual(services["core"]["status"], "running")
                before = time.time()
                code, data = self.request("GET", "/api/metrics")
                self.assertEqual(code, 200)
                self.assertLessEqual(before, data["sample_time"])
                self.assertLessEqual(data["sample_time"], time.time())
                self.assertEqual(len(data["history"]), 31)
                if name == "metrics-offline":
                    self.assertEqual(data["status"], "unavailable")
                    self.assertEqual(data["metrics"], [])
                    self.assertTrue(data["reason"])
                    self.assertEqual(data["history"][-1]["metrics"], [])
                else:
                    validate_snapshot(data)
                    metrics = {item["id"]: item for item in data["metrics"]}
                    self.assertEqual(metrics["npu.core0"]["value"], 0)
                    self.assertEqual(metrics["npu.core2"]["value"], 100)
                    self.assertIsNone(metrics["gpu.fb000000.gpu.load"]["value"])
                    if name == "npu-partial":
                        self.assertIsNone(metrics["npu.core1"]["value"])
                        self.assertEqual(metrics["npu.core1"]["status"], "unavailable")
                        for row in data["history"]:
                            if row["metrics"]:
                                core1 = next(item for item in row["metrics"] if item["id"] == "npu.core1")
                                self.assertIsNone(core1["value"])
                                self.assertEqual(core1["status"], "unavailable")
                    else:
                        self.assertEqual(metrics["npu.core1"]["value"], 12)
                        self.assertNotEqual(data.get("status"), "unavailable")
        self.assertEqual([name for name, _ in dispatched], ["docker-offline", "normal"] * 3)

    def test_metrics_only_scenarios_preserve_authentication_and_csrf_gates(self):
        for gate in ("uninitialized", "login"):
            for name in ("metrics-offline", "npu-partial", "metrics-recovered"):
                self.action("demo.scenario", {"name": gate})
                payload = {"operation": "demo.scenario", "params": {"name": name}}
                self.assertEqual(self.request("POST", "/api/action", payload, {"X-CSRF-Token": "invalid"})[0], 403)
                self.assertEqual(self.request("POST", "/api/action", payload, {"Origin": "http://attacker.invalid"})[0], 403)
                self.assertFalse(self.request("GET", "/api/bootstrap")[1]["authenticated"])
                self.assertEqual(self.request("GET", "/api/metrics")[0], 401)
                self.assertEqual(self.action("demo.scenario", {"name": name})[0], 200)
                self.assertTrue(self.request("GET", "/api/bootstrap")[1]["authenticated"])
                self.assertEqual(self.request("GET", "/api/metrics")[0], 200)
                self.assertEqual(self.request("POST", "/api/login", {})[0], 400)
                self.assertEqual(self.request("POST", "/api/terminal/grant", {})[0], 503)

    def test_gate_scenarios_refuse_management_and_real_credentials(self):
        for scenario in ("uninitialized", "login"):
            self.assertEqual(self.action("demo.scenario", {"name": scenario})[0], 200)
            _, state = self.request("GET", "/api/bootstrap")
            self.assertFalse(state["authenticated"])
            self.assertEqual(state["initialized"], scenario != "uninitialized")
            self.assertEqual(self.request("GET", "/api/state")[0], 401)
            self.assertEqual(self.request("GET", "/api/metrics")[0], 401)
            self.assertEqual(self.action("config.apply", {"key": "host.hostname", "value": "blocked"})[0], 401)
            self.assertEqual(self.request("POST", "/api/login", {})[0], 400)
        self.assertEqual(self.action("demo.scenario", {"name": "normal"})[0], 200)
        self.assertEqual(self.request("GET", "/api/state")[0], 200)
        self.assertEqual(self.request("POST", "/api/terminal/grant", {})[0], 503)

    def test_rebuild_failure_runs_fixture_restore_instead_of_claiming_it(self):
        from haos_manager.containers import FIXTURE_ID, FIXTURE_NEW_IMAGE
        self.assertTrue(self.action("container.adopt", {"id": FIXTURE_ID, "confirm": True})[1]["result"]["ok"])
        preview = self.action("container.preview", {"id": FIXTURE_ID, "image": FIXTURE_NEW_IMAGE})[1]["result"]
        self.action("demo.scenario", {"name": "rebuild-failure"})
        code, response = self.action("container.rebuild", {"token": preview["token"]})
        self.assertEqual(code, 200)
        self.assertFalse(response["result"]["ok"])
        self.assertTrue(response["result"]["restored"])
        item = self.action("container.inspect", {"id": FIXTURE_ID})[1]["result"]
        self.assertEqual(item["name"], "demo")

    def test_malformed_scenario_does_not_crash_request_handler(self):
        self.assertEqual(self.action("demo.scenario", ["normal"])[0], 400)
        self.assertTrue(self.request("GET", "/api/bootstrap")[1]["authenticated"])


class IntegrationTests(unittest.TestCase):
    def test_service_privilege_boundaries_and_no_ha_dependency(self):
        units = PACKAGE / "systemd"
        web = (units / "haos-manager.service").read_text()
        self.assertIn("User=haos-manager", web)
        self.assertIn("NoNewPrivileges=yes", web)
        self.assertIn("CapabilityBoundingSet=\n", web)
        self.assertIn("TemporaryFileSystem=/mnt/data:ro", web)
        self.assertIn("BindReadOnlyPaths=/mnt/data/haos-manager/web", web)
        for name in ("haos-manager.service", "haos-manager-broker.service", "haos-manager-metrics.service"):
            content = (units / name).read_text()
            self.assertNotRegex(content, r"(?m)^Requires=.*(?:docker|hassio|supervisor)")
        metrics = (units / "haos-manager-metrics.service").read_text()
        self.assertIn("ProtectKernelTunables=yes", metrics)
        self.assertIn("RestrictAddressFamilies=AF_UNIX", metrics)
        self.assertIn("ProtectSystem=strict", metrics)
        self.assertIn("CapabilityBoundingSet=\n", metrics)
        socket = (units / "haos-manager.socket").read_text()
        self.assertIn("ConditionPathExists=/mnt/data/haos-manager/web/config.json", socket)
        self.assertIn("ListenStream=127.0.0.1:58765", socket)
        self.assertNotIn("BindToDevice", socket)
        restore = (units / "haos-manager-restore.service").read_text()
        self.assertIn("DefaultDependencies=no", restore)
        self.assertIn("ExecStart=/usr/sbin/haos-manager restore", restore)
        self.assertNotIn("ConditionPathExists", restore)
        self.assertIn("RuntimeDirectory=haos-manager-metrics", metrics)
        self.assertFalse((PACKAGE / "mnt/data/haos-manager/private/admin.json").exists())
        self.assertTrue((PACKAGE / "sbin/haos-manager").stat().st_mode & 0o111)

    def test_board_overlay_carries_no_manager_addon_files(self):
        overlay = ROOT / "buildroot-external/board/radxa/rock5b/rootfs-overlay"
        self.assertEqual(list(overlay.rglob("*haos-manager*")), [])
        self.assertFalse((overlay / "usr/sbin/haos-manager").exists())

    def test_addon_subpackages_require_manager_option(self):
        for name in ("haos-manager-deps", "haos-manager-xterm", "haos-manager-xterm-addon-fit", "haos-manager-tweetnacl", "haos-rock5b-metrics"):
            with self.subTest(package=name):
                config = (ROOT / "buildroot-external/package" / name / "Config.in").read_text()
                self.assertIn("depends on BR2_PACKAGE_HAOS_ROCK5B_MANAGER", config)

    def test_metrics_vendor_hash_registered_for_fixed_commit(self):
        package = ROOT / "buildroot-external/package/haos-rock5b-metrics"
        makefile = (package / "haos-rock5b-metrics.mk").read_text()
        version = next(line.split(" = ")[1] for line in makefile.splitlines()
                       if line.startswith("HAOS_ROCK5B_METRICS_VERSION = "))
        hashes = (package / "haos-rock5b-metrics.hash").read_text()
        entries = {name: digest for digest, name in
                   (line.split()[1:3] for line in hashes.splitlines() if line.startswith("sha256 "))}
        name = f"haos-rock5b-metrics-{version}-go2.tar.gz"
        self.assertIn(name, entries)
        self.assertRegex(entries[name], r"^[0-9a-f]{64}$")

    def test_metrics_install_bins_matches_built_binary(self):
        # The fixed Buildroot golang-package installs INSTALL_BINS (default
        # RAWNAME), not BIN_NAME; a mismatch fails the install step.
        makefile = (ROOT / "buildroot-external/package/haos-rock5b-metrics/haos-rock5b-metrics.mk").read_text()
        values = dict(line.split(" = ", 1) for line in makefile.splitlines()
                      if line.startswith("HAOS_ROCK5B_METRICS_") and " = " in line)
        self.assertEqual(values["HAOS_ROCK5B_METRICS_INSTALL_BINS"].split(),
                         [values["HAOS_ROCK5B_METRICS_BIN_NAME"]])

    def test_manager_package_installs_units_links_tmpfiles_and_cli(self):
        makefile = (PACKAGE / "haos-rock5b-manager.mk").read_text()
        for fragment in ("sbin/haos-manager", "tmpfiles.d/haos-manager.conf", "$(@D)/systemd/*",
                         "systemd/dropbear.service.d/10-haos-manager.conf",
                         "multi-user.target.wants/haos-manager-broker.service",
                         "multi-user.target.wants/haos-manager-metrics.service",
                         "multi-user.target.wants/haos-manager-restore.service",
                         "sockets.target.wants/haos-manager.socket",
                         "haos-bind.target.wants/haos-manager-docker-conf.service",
                         "haos-bind.target.wants/etc-docker-daemon.json.mount"):
            self.assertIn(fragment, makefile)

    def test_kernel_and_npu_baseline_unchanged(self):
        config = (ROOT / "buildroot-external/configs/rock5b_defconfig").read_text()
        self.assertIn('BR2_LINUX_KERNEL_CUSTOM_VERSION_VALUE="6.18.71"', config)
        self.assertIn("BR2_PACKAGE_PYTHON3_SSL=y", config)
        npu = (ROOT / "buildroot-external/package/rknpu/rknpu.mk").read_text()
        self.assertIn("a6bcdb120b8a21255c6520f0504a13a5d37b9045", npu)


if __name__ == "__main__":
    unittest.main()
