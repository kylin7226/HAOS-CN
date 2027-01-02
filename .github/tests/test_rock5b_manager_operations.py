"""Isolated operation fixtures: no board, Docker daemon, HA token or host writes."""
import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
sys.path.insert(0, str(SOURCE))
from haos_manager.operations import Operations
from haos_manager.auth import atomic_json, password_record, verify_password, private_json
from haos_manager.containers import (Containers, Engine, FIXTURE_ID, MANAGED_ID,
                                    FIXTURE_IMAGE, FIXTURE_NEW_IMAGE)
from haos_manager.hardware import Hardware
from haos_manager.host import Host, Rejected, Runner, Store, redact


class OperationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="manager-test-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.ops = Operations(self.base / "never-created", fixture=True)
        self.engine = self.ops.containers.engine
        self.now = 100.0
        self.ops.containers.clock = lambda: self.now
        self.ops.hardware.clock = lambda: self.now

    async def call(self, operation, **params):
        return await self.ops.dispatch(operation, params)

    async def adopt(self, identity=FIXTURE_ID):
        result = await self.call("container.adopt", id=identity, confirm=True)
        self.assertTrue(result["ok"], result)
        return result

    async def rebuild_preview(self):
        await self.adopt()
        result = await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE)
        self.assertTrue(result["ok"], result)
        return result

    async def test_fixture_snapshot_is_deterministic_and_does_not_write_or_spawn(self):
        with patch("asyncio.create_subprocess_exec", side_effect=AssertionError("host execution")), \
                patch("asyncio.open_unix_connection", side_effect=AssertionError("Docker access")):
            first = await self.call("state.snapshot")
            second = await Operations(self.base / "other", fixture=True).dispatch("state.snapshot", {})
            self.assertEqual(first, second)
            self.assertEqual(set(first), {"host", "services", "containers", "hardware", "disks", "settings"})
            self.assertTrue(first["host"]["fixture"])
            for item in first["services"]:
                self.assertTrue({"id", "status", "reason"} <= set(item))
            self.assertNotIn("never-display", json.dumps(first))
            self.assertEqual(list(self.base.iterdir()), [])

    async def test_snapshot_extras_contract_and_degrade_to_na(self):
        ops = Operations(self.base / "prod", fixture=False)
        ops._services = AsyncMock(return_value=[])
        ops.containers.snapshot = AsyncMock(return_value=[])
        ops.containers.disks = Mock(return_value=[])
        (self.base / "web").mkdir()
        (self.base / "web/config.json").write_text(json.dumps({"version": 2, "listen": "all", "port": 60000}))
        (self.base / "prod").mkdir()
        atomic_json(self.base / "prod/admin.json", password_record("kylin", "existing-password-123"))

        async def run(argv, timeout=15):
            if argv[0] == "/sbin/ip":
                return json.dumps([{"ifname": "eth0", "operstate": "UP",
                                    "addr_info": [{"local": "192.168.1.50", "prefixlen": 24}]}])
            if argv[0] == "/usr/bin/rauc":
                return json.dumps({"booted": "A"})
            raise Rejected("unexpected binary")

        ops.runner.run = run
        ops.ssh.snapshot = Mock(return_value={"ok": False, "readonly": True, "supported": True,
                                             "fixture": False, "status": "inactive", "enabled": False,
                                             "port": 22222, "listening_ports": [], "configured": {},
                                             "public_keys": [], "sources": [], "pending": None,
                                             "last_transaction": None, "reason": "非 HAOS 测试环境"})
        result = await ops.dispatch("snapshot", {})
        host = result["host"]
        self.assertEqual(host["slot"], "A")
        self.assertEqual(host["network"][0]["name"], "eth0")
        self.assertEqual(host["network"][0]["addresses"], "192.168.1.50/24")
        self.assertIn("uptime", host)
        self.assertEqual(result["settings"]["version"], "0.1.0")
        self.assertEqual(result["settings"]["manager"], {"username": "kylin", "listen": "全部网卡 (0.0.0.0 / ::)",
                                                         "port": 60000, "protocol": "HTTP", "editable": True})

        async def bad(argv, timeout=15):
            return "not-json"

        ops.runner.run = bad
        (self.base / "web/config.json").unlink()
        (self.base / "prod/admin.json").unlink()
        result = await ops.dispatch("snapshot", {})
        self.assertIsNone(result["host"]["slot"])
        self.assertEqual(result["host"]["network"], [])
        self.assertEqual(result["settings"]["manager"], {"username": None, "listen": "全部网卡 (0.0.0.0 / ::)",
                                                         "port": 58765, "protocol": "HTTP", "editable": True})

    async def test_manager_credentials_updates_account_atomically(self):
        ops = Operations(self.base / "prod", fixture=False)
        (self.base / "prod").mkdir()
        admin_path = self.base / "prod/admin.json"
        atomic_json(admin_path, password_record("admin", "current-password-123"))
        with patch("haos_manager.operations.os", types.SimpleNamespace(geteuid=lambda: 0)):
            denied = await ops.dispatch("manager.credentials", {"current_password": "wrong-password-xx", "username": "admin", "password": ""})
            self.assertFalse(denied["ok"])
            result = await ops.dispatch("manager.credentials", {"current_password": "current-password-123",
                                                                 "username": "newadmin", "password": "new-password-456"})
            self.assertEqual(result, {"ok": True, "relogin": True, "username": "newadmin"})
            self.assertTrue(verify_password(private_json(admin_path), "newadmin", "new-password-456"))
            self.assertFalse(verify_password(private_json(admin_path), "admin", "current-password-123"))
            renamed = await ops.dispatch("manager.credentials", {"current_password": "new-password-456", "username": "admin2"})
            self.assertTrue(renamed["ok"])
            self.assertTrue(verify_password(private_json(admin_path), "admin2", "new-password-456"))
        readonly = await Operations(self.base / "fixture", fixture=True).dispatch(
            "manager.credentials", {"current_password": "x", "username": "admin"})
        self.assertTrue(readonly["readonly"])

    async def test_metrics_token_lifecycle_and_verification(self):
        ops = Operations(self.base / "prod", fixture=False)
        (self.base / "prod").mkdir()
        token_path = self.base / "prod/metrics-token.json"
        with patch("haos_manager.operations.os", types.SimpleNamespace(geteuid=lambda: 0)):
            status = await ops.dispatch("metrics.token", {"action": "status"})
            self.assertEqual(status, {"ok": True, "token": None})
            rotated = await ops.dispatch("metrics.token", {"action": "rotate"})
            self.assertTrue(rotated["ok"])
            token = rotated["token"]
            self.assertRegex(token, r"^[A-Za-z0-9_-]{43}$")
            self.assertEqual(private_json(token_path).get("token"), token)
            self.assertEqual(token_path.stat().st_mode & 0o777, 0o600)
            verified = await ops.dispatch("metrics.token", {"action": "verify", "token": token})
            self.assertEqual(verified, {"ok": True, "valid": True})
            wrong = await ops.dispatch("metrics.token", {"action": "verify", "token": "bogus"})
            self.assertEqual(wrong, {"ok": True, "valid": False})
            again = await ops.dispatch("metrics.token", {"action": "status"})
            self.assertEqual(again["token"], token)
            fresh = await ops.dispatch("metrics.token", {"action": "rotate"})
            self.assertNotEqual(fresh["token"], token)
            stale = await ops.dispatch("metrics.token", {"action": "verify", "token": token})
            self.assertEqual(stale, {"ok": True, "valid": False})
            revoked = await ops.dispatch("metrics.token", {"action": "revoke"})
            self.assertEqual(revoked, {"ok": True, "token": None})
            missing = await ops.dispatch("metrics.token", {"action": "verify", "token": fresh["token"]})
            self.assertEqual(missing, {"ok": True, "valid": False})
            bad_action = await ops.dispatch("metrics.token", {"action": "nope"})
            self.assertFalse(bad_action["ok"])
        fixture_status = await Operations(self.base / "fixture", fixture=True).dispatch("metrics.token", {"action": "rotate"})
        self.assertTrue(fixture_status["readonly"])
        fixture_verify = await Operations(self.base / "fixture", fixture=True).dispatch(
            "metrics.token", {"action": "verify", "token": "fixture-metrics-token"})
        self.assertEqual(fixture_verify, {"ok": True, "valid": True})

    async def test_manager_listener_persists_port_and_schedules_restart(self):
        ops = Operations(self.base / "prod", fixture=False)
        (self.base / "web").mkdir()
        config_path = self.base / "web/config.json"
        config_path.write_text(json.dumps({"version": 2, "listen": "all", "port": 58765}))
        runner = AsyncMock(return_value="")
        original_sleep = asyncio.sleep

        async def fast_sleep(_):
            await original_sleep(0)

        with patch("haos_manager.operations.os", types.SimpleNamespace(geteuid=lambda: 0, chown=lambda *args: None)), \
                patch("haos_manager.operations.pwd.getpwnam", return_value=type("User", (), {"pw_gid": 123})()), \
                patch("haos_manager.operations.restore_listener") as restore, \
                patch("haos_manager.operations.asyncio.sleep", new=fast_sleep):
            ops.runner.run = runner
            result = await ops.dispatch("manager.listener", {"port": 60000})
            self.assertEqual(result, {"ok": True, "port": 60000, "restart_scheduled": True})
            self.assertEqual(json.loads(config_path.read_text())["port"], 60000)
            restore.assert_called_once_with({"version": 2, "listen": "all", "port": 60000})
            for _ in range(5):
                await original_sleep(0)
            runner.assert_awaited_once_with(["/usr/bin/systemctl", "restart", "haos-manager.socket", "haos-manager.service"], timeout=30)
            invalid = await ops.dispatch("manager.listener", {"port": 8123})
            self.assertFalse(invalid["ok"])
        readonly = await Operations(self.base / "fixture", fixture=True).dispatch("manager.listener", {"port": 60000})
        self.assertTrue(readonly["readonly"])

    async def test_fixed_field_editor_preview_binding_and_descriptors(self):
        result = await self.call("config.preview", key="host.hostname", value="fixture-new")
        self.assertTrue(result["supported"])
        self.assertTrue((await self.call("config.apply", key="host.hostname", value="fixture-new"))["ok"])
        self.assertFalse((await self.call("config.apply", key="host.hostname", value="fixture-new"))["ok"])
        await self.call("config.preview", key="host.hostname", value="one")
        self.assertFalse((await self.call("config.apply", key="host.hostname", value="two"))["ok"])
        self.assertTrue((await self.call("config.preview", key="services.manager.no_proxy", value="*"))["readonly"])
        production = Operations(self.base / "production")
        result = await production.dispatch("config.preview", {"key": "host.hostname", "value": "valid-host"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["supported"])
        self.assertFalse(result["readonly"])
        descriptors = self.ops.host.settings_snapshot()["fields"]
        self.assertTrue(descriptors["network.ipv4"]["readonly"])
        self.assertFalse((await self.call("config.preview", key="services.manager.LD_PRELOAD", value="evil"))["ok"])

    async def test_fixture_edge_scenarios_do_not_enable_production_simulation(self):
        result = await self.call("demo.scenario", name="ha-offline")
        self.assertTrue(result["fixture"])
        snapshot = await self.call("snapshot")
        self.assertEqual(snapshot["services"][0]["status"], "unavailable")
        self.assertTrue((await self.call("ha.action", target="core", action="restart"))["readonly"])
        await self.call("demo.scenario", name="docker-offline")
        snapshot = await self.call("snapshot")
        self.assertEqual(snapshot["containers"][0]["status"], "unavailable")
        self.assertTrue((await self.call("container.inspect", id=FIXTURE_ID))["readonly"])
        await self.call("demo.scenario", name="normal")
        preview = await self.rebuild_preview()
        await self.call("demo.scenario", name="rebuild-failure")
        result = await self.call("container.rebuild", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["restored"])
        production = Operations(self.base / "production")
        self.assertTrue((await production.dispatch("demo.scenario", {"name": "normal"}))["readonly"])
        self.assertFalse((await self.call("demo.scenario", name="arbitrary"))["ok"])

    async def test_cli_and_supervisor_faults_preserve_independent_host_recovery(self):
        for scenario in ("cli-offline", "supervisor-offline"):
            await self.call("demo.scenario", name=scenario)
            snapshot = await self.call("snapshot")
            services = {item["id"]: item for item in snapshot["services"]}
            self.assertEqual(services["core"]["status"], "unavailable")
            self.assertEqual(services["supervisor"]["actions"], ["restart"])
            self.assertTrue((await self.call("logs.read", source="core"))["readonly"])
            self.assertTrue((await self.call("logs.read", source="host"))["ok"])
            self.assertTrue((await self.call("ha.action", target="core", action="update"))["readonly"])
            self.assertTrue((await self.call("ha.action", target="supervisor", action="restart"))["ok"])

    async def test_production_is_not_fixture_and_nonroot_writes_are_disabled(self):
        ops = Operations(self.base / "production")
        self.assertFalse(ops.fixture)
        self.assertIsInstance(ops.containers.engine, Engine)
        with patch("haos_manager.operations.os.geteuid", return_value=1000), \
                patch.object(ops.containers.engine, "action", new_callable=AsyncMock) as action:
            result = await ops.dispatch("container.action", {"id": FIXTURE_ID, "action": "start"})
            self.assertTrue(result["readonly"])
            action.assert_not_awaited()
        self.assertFalse((self.base / "production").exists())

    async def test_invalid_operations_and_fields_are_not_executable(self):
        cases = [("state.snapshot;id", {}), ("exec", {"argv": ["id"]}),
                 ("container.inspect", {"id": FIXTURE_ID, "url": "http://evil"}),
                 ("container.inspect", {"id": "x; touch /tmp/evil"}),
                 ("container.inspect", {"id": "../containers/json"}),
                 ("disk.preview", {"path": "/mnt/data"}), ("state.snapshot", {"fixture": True}),
                 ("logs.read", {"source": "../../etc/shadow"})]
        for operation, params in cases:
            with self.subTest(operation=operation, params=params):
                result = await self.ops.dispatch(operation, params)
                self.assertFalse(result["ok"])
        self.assertEqual(self.engine.calls, [])

    async def test_logs_literal_filter_line_limit_and_secret_masking(self):
        result = await self.call("logs.read", source="host", lines=1)
        self.assertEqual(len(result["lines"]), 1)
        self.assertNotIn("fixture-hidden", json.dumps(result))
        self.assertIn("***", result["lines"][0])
        self.assertTrue(result["truncated"])
        result = await self.call("logs.read", source="host", filter=".*;$(id)")
        self.assertEqual(result["lines"], [])
        filtered = await self.call("logs.read", source="host", lines=1, filter="does-not-match")
        self.assertEqual(filtered["lines"], [])
        self.assertTrue(filtered["truncated"])
        complete = await self.call("logs.read", source="host", lines=2, filter="does-not-match")
        self.assertEqual(complete["lines"], [])
        self.assertFalse(complete["truncated"])
        for changes in ({"lines": 0}, {"lines": 501}, {"lines": True}, {"filter": "\n"}, {"filter": "x" * 129}):
            self.assertFalse((await self.call("logs.read", source="host", **changes))["ok"])

    async def test_config_field_validation_and_revision_replay(self):
        preview = await self.call("config.preview", service="host", changes={"hostname": "rock5b-new"})
        self.assertTrue(preview["ok"])
        result = await self.call("config.apply", service="host", changes={"hostname": "rock5b-new"}, revision=preview["revision"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["revision"], 1)
        stale = await self.call("config.apply", service="host", changes={"hostname": "again"}, revision=0)
        self.assertFalse(stale["ok"])
        self.assertEqual(self.ops.host.settings["host"]["hostname"], "rock5b-new")
        for changes in ({"hostname": "a;id"}, {"timezone": "../../etc/passwd"}, {"timezone": "Missing/Zone"},
                        {"ntp_servers": ["pool.org\n[Service]"]}, {"arbitrary_env": "x"}):
            self.assertFalse((await self.call("config.preview", service="host", changes=changes))["ok"])

    def host_overlay(self):
        etc = self.base / "overlay" / "etc"
        ntp_dir = etc / "systemd" / "timesyncd.conf.d"
        ntp_dir.mkdir(parents=True)
        (etc / "hostname").write_text("rock5b\n")
        (etc / "localtime").symlink_to("/usr/share/zoneinfo/Etc/UTC")
        return {**Host.OVERLAY, "hostname": str(etc / "hostname"),
                "timezone": str(etc / "localtime"),
                "ntp_servers": str(ntp_dir / "20-custom.conf")}

    async def test_production_host_basic_parameters_write_readback_and_rollback(self):
        overlay = self.host_overlay()
        ops = Operations(self.base / "production", fixture=False)
        ops.host = Host(overlay=overlay, runtime=False)
        ops.runner.run = AsyncMock(return_value="")
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            preview = await ops.dispatch("config.preview", {"key": "host.hostname", "value": "rock5b-new"})
            self.assertTrue(preview["ok"])
            self.assertTrue(preview["supported"])
            self.assertFalse(preview["readonly"])
            result = await ops.dispatch("config.apply", {"key": "host.hostname", "value": "rock5b-new"})
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["readback"], {"hostname": "rock5b-new"})
            self.assertEqual(Path(overlay["hostname"]).read_text(), "rock5b-new\n")
            self.assertEqual(ops.host.settings_snapshot()["fields"]["host.hostname"]["current"], "rock5b-new")

            preview = await ops.dispatch("config.preview", {"key": "host.timezone", "value": "Asia/Shanghai"})
            self.assertTrue(preview["ok"])
            result = await ops.dispatch("config.apply", {"key": "host.timezone", "value": "Asia/Shanghai"})
            self.assertTrue(result["ok"], result)
            self.assertEqual(os.readlink(overlay["timezone"]), "/usr/share/zoneinfo/Asia/Shanghai")

            preview = await ops.dispatch("config.preview", {"key": "host.ntp", "value": "time.cloudflare.com ntp.aliyun.com"})
            self.assertTrue(preview["ok"])
            result = await ops.dispatch("config.apply", {"key": "host.ntp", "value": "time.cloudflare.com ntp.aliyun.com"})
            self.assertTrue(result["ok"], result)
            ops.runner.run.assert_awaited_with(["/usr/bin/systemctl", "restart", "systemd-timesyncd.service"], timeout=15)
            before = Path(overlay["ntp_servers"]).read_text()
            self.assertIn("NTP=time.cloudflare.com ntp.aliyun.com", before)

            ops.runner.run = AsyncMock(side_effect=Rejected("restart failed"))
            preview = await ops.dispatch("config.preview", {"key": "host.ntp", "value": "time.other.example"})
            self.assertTrue(preview["ok"])
            result = await ops.dispatch("config.apply", {"key": "host.ntp", "value": "time.other.example"})
            self.assertFalse(result["ok"])
            self.assertTrue(result["rolled_back"])
            self.assertEqual(Path(overlay["ntp_servers"]).read_text(), before)

            ops.runner.run = AsyncMock(return_value="")
            preview = await ops.dispatch("config.preview", {"service": "host", "changes": {"hostname": "general-host"}})
            self.assertTrue(preview["ok"])
            result = await ops.dispatch("config.apply", {"service": "host", "changes": {"hostname": "general-host"},
                                                         "revision": preview["revision"]})
            self.assertTrue(result["ok"], result)
            self.assertEqual(Path(overlay["hostname"]).read_text(), "general-host\n")

    async def test_host_apply_readback_mismatch_restores_previous_file(self):
        overlay = self.host_overlay()
        host = Host(overlay=overlay, runtime=False)
        with patch.object(host, "_read_hostname_value", return_value="different"):
            with self.assertRaises(Rejected):
                host.apply("host", {"hostname": "new-host"}, 0)
        self.assertEqual(Path(overlay["hostname"]).read_text(), "rock5b\n")
        self.assertEqual(host.revision, 0)

    async def test_host_config_production_boundaries_and_overlay_reason(self):
        host = Host()
        preview = host.preview("host", {"hostname": "new-host"})
        self.assertTrue(preview["supported"])
        self.assertFalse(preview["readonly"])
        for service, changes in (("ssh", {"port": 22223}), ("manager", {"port": 8098}),
                                 ("network", {"connection": "wired", "method": "auto"})):
            preview = host.preview(service, changes)
            self.assertTrue(preview["readonly"])
            result = host.apply(service, changes, None)
            self.assertTrue(result["readonly"])
            self.assertTrue(result["reason"])
        missing = Host(overlay={**Host.OVERLAY, "hostname": str(self.base / "missing" / "hostname")}, runtime=False)
        with self.assertRaises(Rejected):
            missing.apply("host", {"hostname": "new-host"}, 0)
        self.assertEqual(host.OVERLAY["hostname"], "/mnt/overlay/etc/hostname")
        self.assertEqual(host.OVERLAY["ssh"], "/mnt/overlay/root/.ssh/authorized_keys")
        self.assertRegex(host.REASONS["network"], r"new|新连接")

    async def test_network_ssh_port_validation(self):
        cases = [("network", {"method": "manual"}), ("network", {"gateway": "$(id)"}),
                 ("network", {"dns": ["evil;id"]}), ("network", {"connection": "--help"}),
                 ("ssh", {"public_keys": ["command=\"id\" ssh-ed25519 AAAA"]}),
                 ("ssh", {"public_keys": ["ssh-ed25519 AAAA"]}),
                 ("ssh", {"port": 22}), ("manager", {"port": True}),
                 ("manager", {"env": {"LD_PRELOAD": "evil"}})]
        for service, changes in cases:
            self.assertFalse((await self.call("config.preview", service=service, changes=changes))["ok"])

    async def test_configuration_counter_does_not_wrap(self):
        self.ops.host.revision = 2**53 - 1
        result = await self.call("config.apply", service="host", changes={"hostname": "new"}, revision=2**53 - 1)
        self.assertFalse(result["ok"])
        self.assertEqual(self.ops.host.revision, 2**53 - 1)

    async def test_cpu_dynamic_governor_frequency_range_and_stale_revision(self):
        changes = {"policy": "policy0", "governor": "schedutil", "min_khz": 600000, "max_khz": 1200000}
        preview = await self.call("config.preview", service="cpu", changes=changes)
        self.assertTrue(preview["ok"], preview)
        result = await self.call("config.apply", service="cpu", changes=changes, revision=preview["revision"])
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["persistent"])
        stale = await self.call("config.apply", service="cpu", changes=changes, revision=preview["revision"])
        self.assertFalse(stale["ok"])
        for extra in ({"governor": "powersave"}, {"min_khz": 1}, {"max_khz": 1900000},
                      {"min_khz": 700000}, {"min_khz": 1800000, "max_khz": 408000}, {"policy": "../policy0"}):
            self.assertFalse((await self.call("config.preview", service="cpu", changes={**changes, **extra}))["ok"])

    async def test_cpu_production_writes_are_readonly_even_as_root(self):
        hardware = Hardware()
        with patch.object(hardware, "snapshot", side_effect=AssertionError("production CPU must not inspect/write sysfs")):
            preview = hardware.preview("cpu", {"policy": "policy0", "governor": "schedutil"})
            self.assertTrue(preview["readonly"])
            result = hardware.apply("cpu", {"policy": "policy0", "governor": "schedutil"}, "revision")
            self.assertTrue(result["readonly"])
            self.assertFalse(result.get("ok"))

    async def test_mpp_requires_separate_authorization_and_restores_old_fixture_value(self):
        denied = await self.call("config.apply", service="mpp", changes={"enabled": True, "authorized": False, "ttl": 10})
        self.assertFalse(denied["ok"])
        result = await self.call("config.apply", service="mpp", changes={"enabled": True, "authorized": True, "ttl": 10})
        self.assertTrue(result["ok"])
        self.assertTrue(result["restores_old_value"])
        repeated = await self.call("config.apply", service="mpp", changes={"enabled": True, "authorized": True, "ttl": 10})
        self.assertFalse(repeated["ok"])
        self.now += 10
        mpp = next(item for item in self.ops.hardware.snapshot() if item["id"] == "mpp")
        self.assertFalse(mpp["enabled"])
        hardware = Hardware()
        result = hardware.apply("mpp", {"enabled": True, "authorized": True, "ttl": 10})
        self.assertTrue(result["readonly"])
        self.assertTrue(hardware.apply("gpu", {"level": 1})["readonly"])
        for service_call in ("config.preview", "config.apply"):
            fan = await self.call(service_call, service="fan", changes={"level": 1}, revision=0)
            self.assertFalse(fan["ok"], fan)
        fixture_hw = Hardware(fixture=True)
        with self.assertRaises(Rejected):
            fixture_hw.preview("fan", {"level": 1})
        fan_entry = next(item for item in fixture_hw.snapshot() if item["kind"] == "fan")
        self.assertTrue(fan_entry["readonly"])

    async def test_ha_action_fixed_allowlist_and_no_managed_docker(self):
        result = await self.call("ha.action", target="core", action="restart")
        self.assertTrue(result["ok"])
        for params in ({"target": "os", "action": "update"}, {"target": "core", "action": "restart;id"},
                       {"target": "core", "action": "restart", "argv": ["--token", "x"]}):
            self.assertFalse((await self.ops.dispatch("ha.action", params))["ok"])
        self.assertEqual(self.engine.calls, [])

    async def test_ha_production_uses_exact_cli_and_masks_data(self):
        ops = Operations(self.base / "production")
        ops.runner.run = AsyncMock(return_value=json.dumps({"result": "ok", "data": {"api_token": "synthetic", "state": "running"}}))
        result = await ops.dispatch("ha.action", {"target": "core", "action": "info"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["api_token"], "***")
        self.assertEqual(ops.runner.run.call_args.args[0], Operations.HA_ACTIONS[("core", "info")])

    async def test_supervisor_restart_only_existing_systemd_unit(self):
        ops = Operations(self.base / "production")
        ops.SUPERVISOR_RESTART_WAIT = 0
        ops.runner.run = AsyncMock(side_effect=["loaded\n", "", ""])
        ops._cli_data = AsyncMock(return_value={"version": "2026.12.0", "healthy": True})
        ops._managed_state = AsyncMock(side_effect=[{"Running": True, "StartedAt": "old"},
                                                    {"Running": True, "StartedAt": "new"}])
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            result = await ops.dispatch("ha.action", {"target": "supervisor", "action": "restart"})
        self.assertTrue(result["ok"])
        self.assertEqual(ops.runner.run.call_args.args[0], ["/usr/bin/systemctl", "restart", "haos-supervisor.service"])
        ops.runner.run.assert_any_await(["/usr/bin/systemctl", "reset-failed", "haos-supervisor.service"], timeout=5)
        ops.runner.run = AsyncMock(return_value="not-found\n")
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            result = await ops.dispatch("ha.action", {"target": "supervisor", "action": "restart"})
        self.assertTrue(result["readonly"])
        self.assertEqual(ops.runner.run.await_count, 1)

    async def test_managed_inventory_overrides_spoofed_metadata_and_adoption(self):
        item = self.engine.containers[MANAGED_ID]
        item["Name"] = "/friendly"
        item["Config"]["Labels"] = {"manager.independent": "true"}
        self.ops.store.write("adoptions.json", {MANAGED_ID: {"fingerprint": Containers.fingerprint(item), "name": item["Name"]}})
        result = await self.call("container.adopt", id=MANAGED_ID, confirm=True)
        self.assertTrue(result["readonly"])
        self.assertFalse((await self.call("container.action", id=MANAGED_ID, action="start"))["ok"])
        self.assertNotIn(("start", MANAGED_ID), self.engine.calls)

    async def test_reserved_names_and_labels_cannot_be_adopted(self):
        item = self.engine.containers[FIXTURE_ID]
        for name, labels in (("addon_demo", {}), ("hassio_audio", {}), ("homeassistant", {}),
                             ("friendly", {"io.hass.type": "independent"}),
                             ("friendly", {"com.docker.compose.project": "independent"})):
            item["Name"], item["Config"]["Labels"] = "/" + name, labels
            result = await self.call("container.adopt", id=FIXTURE_ID, confirm=True)
            self.assertTrue(result["readonly"], result)

    async def test_unknown_inventory_invalidates_existing_adoption(self):
        await self.adopt()
        self.ops.store.write("managed-inventory.json", {"complete": False, "ids": []})
        result = await self.call("container.inspect", id=FIXTURE_ID)
        self.assertEqual(result["container"]["classification"], "unknown")
        self.assertFalse((await self.call("container.action", id=FIXTURE_ID, action="start"))["ok"])
        self.assertTrue((await self.call("container.adopt", id=FIXTURE_ID, confirm=True))["readonly"])

    async def test_production_inventory_requires_fresh_boot_bound_authority(self):
        containers = self.ops.containers
        containers.fixture = False
        with patch("haos_manager.containers.Path.read_text", return_value="test-boot\n"):
            containers.wall_clock = lambda: 1000
            for record in ({"complete": True, "ids": [], "boot_id": "old", "generated_at": 999, "expires_at": 1020},
                           {"complete": True, "ids": [], "boot_id": "test-boot", "generated_at": 900, "expires_at": 1020},
                           {"complete": True, "ids": [], "boot_id": "test-boot", "generated_at": 999, "expires_at": 999}):
                self.ops.store.write("managed-inventory.json", record)
                self.assertIsNotNone(containers._inventory()[1])
            self.ops.store.write("managed-inventory.json", {"complete": True, "ids": [MANAGED_ID],
                                 "boot_id": "test-boot", "generated_at": 999, "expires_at": 1020})
            self.assertEqual(containers._inventory(), ({MANAGED_ID}, None))

    async def test_forbidden_container_settings_and_mappings_are_readonly(self):
        original = copy.deepcopy(self.engine.containers[FIXTURE_ID])
        cases = [("Config", "User", "0:0"), ("Config", "User", "root"), ("Config", "User", ""),
                 ("Config", "User", "1000:0"), ("HostConfig", "Runtime", "unverified-runtime"),
                 ("HostConfig", "Privileged", True), ("HostConfig", "CapAdd", ["SYS_ADMIN"]),
                 ("HostConfig", "Binds", ["/:/host"]), ("HostConfig", "Binds", ["/run/docker.sock:/sock"]),
                 ("HostConfig", "Binds", ["/mnt/boot:/boot"]), ("HostConfig", "Binds", ["/mnt/data:/data"]),
                 ("HostConfig", "NetworkMode", "host"), ("HostConfig", "PidMode", "host"),
                 ("HostConfig", "Devices", [{"PathOnHost": "/dev/mem"}]),
                 ("HostConfig", "SecurityOpt", ["seccomp=unconfined"]),
                 ("HostConfig", "RestartPolicy", {"Name": "always"}), ("Config", "Volumes", {"/data": {}})]
        for section, key, value in cases:
            with self.subTest(section=section, key=key, value=value):
                self.engine.containers[FIXTURE_ID] = copy.deepcopy(original)
                self.engine.containers[FIXTURE_ID][section][key] = value
                result = await self.call("container.adopt", id=FIXTURE_ID, confirm=True)
                self.assertTrue(result["readonly"], result)

    async def test_env_masked_even_non_secret_values_and_raw_inspect_not_exposed(self):
        result = await self.call("container.inspect", id=FIXTURE_ID)
        self.assertEqual([v["value"] for v in result["container"]["env"]], ["***", "***"])
        self.assertNotIn("never-display", json.dumps(result))
        self.assertNotIn("HostConfig", result["container"])
        self.assertNotIn("Cmd", result["container"])

    async def test_adoption_confirm_and_metadata_change_invalidates_record(self):
        self.assertFalse((await self.call("container.adopt", id=FIXTURE_ID, confirm=False))["ok"])
        await self.adopt()
        self.engine.containers[FIXTURE_ID]["Config"]["Env"].append("NEW=value")
        result = await self.call("container.action", id=FIXTURE_ID, action="start")
        self.assertFalse(result["ok"])
        self.assertNotIn(("start", FIXTURE_ID), self.engine.calls)

    async def test_adopted_actions_and_transitional_state(self):
        await self.adopt()
        self.assertFalse((await self.call("container.action", id=FIXTURE_ID, action="restart"))["ok"])
        for action in ("start", "restart", "stop"):
            self.assertTrue((await self.call("container.action", id=FIXTURE_ID, action=action))["ok"])
        self.engine.containers[FIXTURE_ID]["State"]["Paused"] = True
        self.assertFalse((await self.call("container.action", id=FIXTURE_ID, action="start"))["ok"])
        self.assertFalse((await self.call("container.action", id=FIXTURE_ID, action="exec"))["ok"])

    async def test_rebuild_preserves_complete_backup_and_rollback_old_image(self):
        preview = await self.rebuild_preview()
        old = copy.deepcopy(self.engine.containers[FIXTURE_ID])
        result = await self.call("container.rebuild", token=preview["token"])
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["data_rollback"])
        transaction = self.ops.store.read("rebuilds.json")[preview["token"]]
        self.assertEqual(transaction["backup"], old)
        self.assertIn("API_TOKEN=never-display", transaction["backup"]["Config"]["Env"])
        self.assertNotIn("never-display", json.dumps(result))
        new = self.engine.containers[result["id"]]
        self.assertEqual(new["HostConfig"], old["HostConfig"])
        self.assertEqual(new["Config"], {**old["Config"], "Image": FIXTURE_NEW_IMAGE})
        self.assertFalse((await self.call("disk.preview", ids=[result["id"]]))["ok"])
        rollback = await self.call("container.rollback", token=result["rollback_token"])
        self.assertTrue(rollback["ok"], rollback)
        self.assertEqual(self.engine.containers[FIXTURE_ID], old)
        self.assertNotIn(result["id"], self.engine.containers)
        self.assertIn(FIXTURE_IMAGE, self.engine.images)
        self.assertFalse((await self.call("container.rollback", token=result["rollback_token"]))["ok"])

    async def test_rebuild_create_failure_restores_running_old_container(self):
        preview = await self.rebuild_preview()
        # Preview binds state too: get a fresh preview after starting.
        await self.call("container.action", id=FIXTURE_ID, action="start")
        stale = await self.call("container.rebuild", token=preview["token"])
        self.assertFalse(stale["ok"])
        preview = await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE)
        self.engine.fail_next["create"] = 1
        result = await self.call("container.rebuild", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["restored"], result)
        self.assertEqual(self.engine.containers[FIXTURE_ID]["Name"], "/demo")
        self.assertTrue(self.engine.containers[FIXTURE_ID]["State"]["Running"])
        self.assertEqual(self.engine.containers[FIXTURE_ID]["Config"]["Image"], FIXTURE_IMAGE)

    async def test_rebuild_cancellation_restores_old_before_propagating(self):
        preview = await self.rebuild_preview()
        self.engine.create = AsyncMock(side_effect=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await self.call("container.rebuild", token=preview["token"])
        self.assertEqual(self.engine.containers[FIXTURE_ID]["Name"], "/demo")
        transaction = self.ops.store.read("rebuilds.json")[preview["token"]]
        self.assertEqual(transaction["status"], "restored")
        self.assertEqual(set(self.engine.containers), {FIXTURE_ID, MANAGED_ID})

    async def test_rebuild_ttl_expiring_during_preflight_does_not_stop_old(self):
        preview = await self.rebuild_preview()
        original_image = self.engine.image

        async def image_delayed(reference):
            result = await original_image(reference)
            self.now += 31
            return result

        self.engine.image = image_delayed
        result = await self.call("container.rebuild", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertEqual(self.engine.containers[FIXTURE_ID]["Name"], "/demo")
        self.assertFalse(any(row[0] in {"stop", "rename", "create"} for row in self.engine.calls))

    async def test_rebuild_start_failure_restores_old_and_retains_image(self):
        await self.adopt()
        await self.call("container.action", id=FIXTURE_ID, action="start")
        preview = await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE)
        self.engine.fail_next["start"] = 1
        result = await self.call("container.rebuild", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["restored"], result)
        self.assertEqual(set(self.engine.containers), {FIXTURE_ID, MANAGED_ID})
        self.assertTrue(self.engine.containers[FIXTURE_ID]["State"]["Running"])
        self.assertEqual(len(self.engine.images), 2)

    async def test_rollback_refuses_changed_replacement_and_requires_manual_recovery(self):
        preview = await self.rebuild_preview()
        result = await self.call("container.rebuild", token=preview["token"])
        self.engine.containers[result["id"]]["Config"]["User"] = "0"
        rollback = await self.call("container.rollback", token=preview["token"])
        self.assertFalse(rollback["ok"])
        self.assertIn(result["id"], self.engine.containers)
        self.assertIn(FIXTURE_ID, self.engine.containers)

    async def test_rebuild_failure_reports_unrestorable_name_collision(self):
        preview = await self.rebuild_preview()
        original_create = self.engine.create

        async def broken_create(name, config):
            await original_create(name, config)
            raise Rejected("response lost after create")

        self.engine.create = broken_create
        result = await self.call("container.rebuild", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["restored"])
        self.assertIn("manual", result["reason"])
        self.assertEqual(self.ops.store.read("rebuilds.json")[preview["token"]]["status"], "recovery-required")

    async def test_fixed_arm64_digest_and_local_policy_only(self):
        await self.adopt()
        for image in ("demo:latest", "--privileged", "example.invalid/x@sha256:" + "3" * 64):
            result = await self.call("container.preview", id=FIXTURE_ID, image=image)
            self.assertFalse(result["ok"])
        self.engine.images[FIXTURE_NEW_IMAGE]["Architecture"] = "amd64"
        self.assertFalse((await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE))["ok"])
        self.engine.images[FIXTURE_NEW_IMAGE]["Architecture"] = "arm64"
        self.engine.images[FIXTURE_NEW_IMAGE]["RepoDigests"] = []
        self.assertFalse((await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE))["ok"])

    async def test_expired_rebuild_preview_and_single_use(self):
        preview = await self.rebuild_preview()
        self.now += 30
        self.assertFalse((await self.call("container.rebuild", token=preview["token"]))["ok"])
        self.now += 1
        preview = await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE)
        self.assertTrue((await self.call("container.rebuild", token=preview["token"]))["ok"])
        self.assertFalse((await self.call("container.rebuild", token=preview["token"]))["ok"])

    async def test_operation_counter_exhaustion_and_bounded_pending_plans(self):
        await self.adopt()
        self.ops.containers.counter = Containers.MAX_COUNTER
        result = await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE)
        self.assertFalse(result["ok"])
        self.assertEqual(self.ops.containers.counter, Containers.MAX_COUNTER)
        self.ops.containers.counter = 0
        self.ops.containers.plans = {f"p-{n}": {"expires": self.now + 1} for n in range(128)}
        self.assertFalse((await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE))["ok"])
        self.now += 2
        self.assertTrue((await self.call("container.preview", id=FIXTURE_ID, image=FIXTURE_NEW_IMAGE))["ok"])

    async def test_cleanup_fixed_ids_no_prune_volumes_images_and_replay(self):
        await self.adopt()
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["estimated_bytes"], 4096)
        result = await self.call("disk.clean", token=preview["token"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["removed"], [FIXTURE_ID])
        self.assertIn(MANAGED_ID, self.engine.containers)
        self.assertEqual(len(self.engine.images), 2)
        self.assertFalse((await self.call("disk.clean", token=preview["token"]))["ok"])
        self.assertFalse(any("prune" in row[0] or "volume" in row[0] for row in self.engine.calls))

    async def test_cleanup_requires_stopped_adopted_unique_full_ids(self):
        for ids in ([FIXTURE_ID], [MANAGED_ID], [FIXTURE_ID[:12]], [], [FIXTURE_ID, FIXTURE_ID]):
            self.assertFalse((await self.call("disk.preview", ids=ids))["ok"])
        await self.adopt()
        await self.call("container.action", id=FIXTURE_ID, action="start")
        self.assertFalse((await self.call("disk.preview", ids=[FIXTURE_ID]))["ok"])

    async def test_cleanup_ttl_and_predelete_metadata_recheck(self):
        await self.adopt()
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])
        self.now += 30
        self.assertFalse((await self.call("disk.clean", token=preview["token"]))["ok"])
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])
        self.engine.containers[FIXTURE_ID]["Config"]["Labels"]["io.hass.type"] = "spoof"
        result = await self.call("disk.clean", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["removed"], [])
        self.assertNotIn(("remove", FIXTURE_ID), self.engine.calls)

    async def test_cleanup_expiry_during_target_reinspection_blocks_delete(self):
        await self.adopt()
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])
        inspect = self.engine.inspect

        async def delayed_inspect(identity):
            result = await inspect(identity)
            self.now += 31
            return result

        self.engine.inspect = delayed_inspect
        result = await self.call("disk.clean", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertNotIn(("remove", FIXTURE_ID), self.engine.calls)
        self.assertIn(FIXTURE_ID, self.engine.containers)

    async def test_cleanup_start_race_engine_refuses_without_force(self):
        await self.adopt()
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])

        def start_between_recheck_and_delete(engine, identity):
            engine.containers[identity]["State"].update(Running=True, Status="running")

        self.engine.before_remove = start_between_recheck_and_delete
        result = await self.call("disk.clean", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["removed"], [])
        self.assertTrue(self.engine.containers[FIXTURE_ID]["State"]["Running"])

    async def test_cleanup_partial_completion_is_reported(self):
        second = "c" * 64
        self.engine.containers[second] = self.engine._container(second, "other", FIXTURE_IMAGE)
        await self.adopt()
        await self.adopt(second)
        preview = await self.call("disk.preview", ids=[FIXTURE_ID, second])

        def race(engine, identity):
            if identity == second:
                engine.containers[identity]["State"]["Running"] = True

        self.engine.before_remove = race
        result = await self.call("disk.clean", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["removed"], [FIXTURE_ID])
        self.assertIn(second, self.engine.containers)

    async def test_cleanup_inventory_failure_after_preview_blocks_delete(self):
        await self.adopt()
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])
        self.ops.store.write("managed-inventory.json", {})
        result = await self.call("disk.clean", token=preview["token"])
        self.assertFalse(result["ok"])
        self.assertIn(FIXTURE_ID, self.engine.containers)

    async def test_concurrent_cleanup_token_is_consumed_once(self):
        await self.adopt()
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])
        results = await asyncio.gather(self.call("disk.clean", token=preview["token"]),
                                       self.call("disk.clean", token=preview["token"]))
        self.assertEqual(sum(result["ok"] for result in results), 1)
        self.assertEqual(self.engine.calls.count(("remove", FIXTURE_ID)), 1)


class BusinessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ops = Operations(Path("/fixture/no-host-writes"), fixture=True)
        self.ops.SUPERVISOR_RESTART_WAIT = 0
        self.containers = self.ops.containers
        self.engine = self.containers.engine
        self.now = 100.0
        self.containers.clock = lambda: self.now
        self.containers.wall_clock = lambda: 1000.0 + self.now
        self.boot = patch("haos_manager.containers.Path.read_text", return_value="fixture-boot\n")
        self.boot.start()
        self.addCleanup(self.boot.stop)
        self.root = patch("haos_manager.operations.os.geteuid", return_value=0)
        self.root.start()
        self.addCleanup(self.root.stop)

    def production(self):
        # Only the adapters' paths become production. Store/Engine stay isolated.
        self.ops.fixture = False
        self.containers.fixture = False
        self.ops.runner.run = AsyncMock()
        self.ops.ota_runner.run = AsyncMock()
        self.ops._ota_install = AsyncMock()

    def inventory(self):
        self.production()
        self.engine.containers[MANAGED_ID]["Name"] = "/hassio_orphan"
        versions = {key: "2026.12.0" if key in {"core", "supervisor"} else "1.2.3"
                    for key in ("core", "supervisor", *Containers.PLUGINS)}
        sources = {key: {"version": value} for key, value in versions.items()}
        sources["core"]["image"] = "ghcr.io/home-assistant/qemuarm-64-homeassistant"
        sources["supervisor"].update(arch="aarch64", healthy=True,
                                    addons=[{"slug": "core_ssh", "version": "1.0.0"}])
        sources["addons"] = {"addons": [{"slug": "core_ssh", "version": "1.0.0"}]}
        expected = [("homeassistant", versions["core"], sources["core"]["image"]),
                    ("hassio_supervisor", versions["supervisor"], "ghcr.io/home-assistant/aarch64-hassio-supervisor")]
        expected += [(f"hassio_{key}", versions[key], f"homeassistant/aarch64-hassio-{key}") for key in Containers.PLUGINS]
        expected += [("addon_core_ssh", "1.0.0", "homeassistant/aarch64-addon-ssh")]
        for index, (name, version, repository) in enumerate(expected):
            identity = f"{index + 1:064x}"
            item = self.engine._container(identity, name, FIXTURE_IMAGE)
            item["Config"].update(Image=f"{repository}:{version}",
                                  Labels={"io.hass.version": version, "io.hass.arch": "aarch64"})
            self.engine.containers[identity] = item
        self.containers.inventory_source = AsyncMock(return_value=sources)
        return sources, {f"{i + 1:064x}" for i in range(len(expected))}

    def ha_mutation(self, target="core"):
        self.production()
        before = {"version": "2026.11.0", "version_latest": "2026.12.0", "channel": "stable", "healthy": True}
        after = {**before, "version": "2026.12.0"}
        self.ops._managed_state = AsyncMock(side_effect=[{"Running": True, "StartedAt": "old"},
                                                         {"Running": True, "StartedAt": "new"}])
        self.ops.runner.run = AsyncMock(side_effect=[json.dumps({"result": "ok", "data": before}),
                                                     json.dumps({"result": "ok", "data": {}}),
                                                     json.dumps({"result": "ok", "data": after})])
        return before, after

    async def test_inventory_producer_cross_checks_all_components_and_fresh_boot_ttl(self):
        _, identities = self.inventory()
        result = await self.ops.dispatch("inventory.refresh", {})
        self.assertTrue(result["ok"], result)
        record = self.ops.store.read("managed-inventory.json")
        self.assertEqual(set(record["ids"]), identities | {MANAGED_ID})
        self.assertEqual(record["boot_id"], "fixture-boot")
        self.assertEqual(record["expires_at"] - record["generated_at"], 30)
        self.assertEqual(self.containers.inventory_source.await_count, 2)
        self.assertEqual(self.containers._inventory(), (identities | {MANAGED_ID}, None))
        self.assertFalse((await self.ops.dispatch("inventory.refresh", {"ids": [FIXTURE_ID]}))["ok"])
        self.assertNotIn("never-display", json.dumps(result))

    async def test_inventory_haos_supervisor_latest_alias_uses_version_metadata_not_tag_authority(self):
        sources, _ = self.inventory()
        item = self.engine.containers[f"{2:064x}"]
        item["Config"]["Image"] = "ghcr.io/home-assistant/aarch64-hassio-supervisor:latest"
        result = await self.ops.dispatch("inventory.refresh", {})
        self.assertTrue(result["ok"], result)
        state = await self.ops._managed_state("supervisor", sources["supervisor"])
        self.assertFalse(state["Running"])
        item["Config"]["Labels"]["io.hass.version"] = "old"
        self.assertFalse((await self.ops.dispatch("inventory.refresh", {}))["ok"])
        with self.assertRaises(Rejected):
            await self.ops._managed_state("supervisor", sources["supervisor"])

    async def test_inventory_automatic_adoption_and_ttl_revalidation(self):
        self.inventory()
        result = await self.ops.dispatch("container.adopt", {"id": FIXTURE_ID, "confirm": True})
        self.assertTrue(result["ok"], result)
        self.now += 31
        self.containers.inventory_source.side_effect = Rejected("public CLI unavailable")
        result = await self.ops.dispatch("disk.preview", {"ids": [FIXTURE_ID]})
        self.assertFalse(result["ok"])
        self.assertFalse(self.ops.store.read("managed-inventory.json")["complete"])
        self.assertNotIn(("remove", FIXTURE_ID), self.engine.calls)

    async def test_inventory_partial_plugin_missing_disagreement_never_complete(self):
        for defect in ("plugin", "addon-list", "image", "label", "missing-container", "duplicate-addon"):
            with self.subTest(defect=defect):
                self.setUp_inventory_only()
                sources, _ = self.inventory()
                if defect == "plugin":
                    sources["dns"].pop("version")
                elif defect == "addon-list":
                    sources["addons"]["addons"] = []
                elif defect == "image":
                    self.engine.containers[f"{1:064x}"]["Config"]["Image"] = "wrong:2026.12.0"
                elif defect == "label":
                    self.engine.containers[f"{2:064x}"]["Config"]["Labels"] = {}
                elif defect == "missing-container":
                    del self.engine.containers[f"{3:064x}"]
                else:
                    sources["addons"]["addons"] *= 2
                result = await self.ops.dispatch("inventory.refresh", {})
                self.assertFalse(result["ok"], result)
                self.assertFalse(self.ops.store.read("managed-inventory.json")["complete"])
                view = await self.ops.dispatch("container.inspect", {"id": FIXTURE_ID})
                self.assertEqual(view["classification"], "unknown")

    def setUp_inventory_only(self):
        self.ops = Operations(Path("/fixture/no-host-writes"), fixture=True)
        self.containers, self.engine = self.ops.containers, self.ops.containers.engine
        self.containers.clock = lambda: self.now
        self.containers.wall_clock = lambda: 1000 + self.now

    async def test_inventory_legacy_and_new_app_names_orphans_remain_protected(self):
        _, identities = self.inventory()
        addon = self.engine.containers[f"{8:064x}"]
        addon["Name"] = "/app_core_ssh"
        orphan = self.engine._container("d" * 64, "app_removed", FIXTURE_IMAGE)
        self.engine.containers[orphan["Id"]] = orphan
        result = await self.ops.dispatch("inventory.refresh", {})
        self.assertTrue(result["ok"], result)
        self.assertIn(orphan["Id"], self.containers._inventory()[0])
        duplicate = copy.deepcopy(addon)
        duplicate.update(Id="e" * 64, Name="/addon_core_ssh")
        self.engine.containers[duplicate["Id"]] = duplicate
        self.assertFalse((await self.ops.dispatch("inventory.refresh", {}))["ok"])

    async def test_inventory_changed_during_scan_and_cancel_revoke_old_authority(self):
        sources, _ = self.inventory()
        changed = copy.deepcopy(sources)
        changed["core"]["version"] = "2026.12.1"
        self.containers.inventory_source.side_effect = [sources, changed]
        self.assertFalse((await self.ops.dispatch("inventory.refresh", {}))["ok"])
        self.containers.inventory_source.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.ops.dispatch("inventory.refresh", {})
        self.assertFalse(self.ops.store.read("managed-inventory.json")["complete"])

    async def test_inventory_source_exact_public_cli_no_invented_subcommands(self):
        self.production()
        self.ops.runner.run.return_value = '{"result":"ok","data":{}}'
        await self.ops._inventory_sources()
        commands = [call.args[0] for call in self.ops.runner.run.await_args_list]
        self.assertIn(["/usr/bin/ha", "addons", "--no-progress", "--raw-json"], commands)
        for plugin in Containers.PLUGINS:
            self.assertIn(["/usr/bin/ha", plugin, "info", "--no-progress", "--raw-json"], commands)
        self.assertFalse(any("list" in argv or "--api-token" in argv or "plugins" in argv for argv in commands))
        self.assertEqual(len(commands), 8)

    async def test_inventory_tolerates_optional_plugin_the_supervisor_never_installed(self):
        # Board fact: `ha multicast info` answers version null / enabled false and no container exists.
        sources, identities = self.inventory()
        absent = f"{6:064x}"
        self.assertEqual(self.engine.containers[absent]["Name"], "/hassio_multicast")
        del self.engine.containers[absent]
        sources["multicast"] = {"version": None, "enabled": False}
        result = await self.ops.dispatch("inventory.refresh", {})
        self.assertTrue(result["ok"], result)
        self.assertNotIn(absent, self.containers._inventory()[0])
        self.assertTrue(identities - {absent} <= self.containers._inventory()[0])
        # A null version without the Supervisor's "not installed" answer is still a refusal.
        sources["multicast"] = {"version": None}
        self.assertFalse((await self.ops.dispatch("inventory.refresh", {}))["ok"])

    @staticmethod
    def stats(sample):
        return {"read": f"2026-01-01T00:00:{sample * 2:02d}Z",
                "cpu_stats": {"cpu_usage": {"total_usage": sample * 200}, "system_cpu_usage": sample * 1000, "online_cpus": 8},
                "memory_stats": {"usage": 1024, "limit": 8192},
                "networks": {"eth0": {"rx_bytes": sample * 100, "tx_bytes": sample * 50}},
                "blkio_stats": {"io_service_bytes_recursive": [{"op": "Read", "value": sample * 80},
                                                               {"op": "Write", "value": sample * 40}]}}

    async def test_resources_two_shared_samples_every_two_seconds_all_counters(self):
        item = self.engine.containers[FIXTURE_ID]
        item["State"].update(Running=True, Status="running", Health={"Status": "healthy"})
        item["RestartCount"] = 3
        self.engine.stats = AsyncMock(side_effect=[self.stats(1), self.stats(2)])
        first = await self.containers.snapshot()
        resource = next(row for row in first if row["id"] == FIXTURE_ID)["resources"]
        self.assertIsNone(resource["cpu_percent"])
        self.assertEqual(resource["status"], "warming")
        same = await asyncio.gather(*(self.containers.snapshot() for _ in range(12)))
        self.assertEqual(self.engine.stats.await_count, 1)
        same[0][0]["resources"]["memory_bytes"] = "mutated"
        self.assertNotEqual((await self.containers.snapshot())[0]["resources"]["memory_bytes"], "mutated")
        self.now += 2
        second = next(row for row in await self.containers.snapshot() if row["id"] == FIXTURE_ID)["resources"]
        self.assertEqual(second["cpu_percent"], 160.0)
        self.assertEqual(second["memory_bytes"], 1024)
        self.assertEqual(second["memory_limit_bytes"], 8192)
        self.assertEqual(second["net_rx_bytes_per_second"], 50)
        self.assertEqual(second["net_tx_bytes_per_second"], 25)
        self.assertEqual(second["block_read_bytes_per_second"], 40)
        self.assertEqual(second["block_write_bytes_per_second"], 20)
        self.assertEqual(second["health"], "healthy")
        self.assertEqual(second["restarts"], 3)
        self.assertEqual(self.engine.stats.await_count, 2)

    async def test_null_health_does_not_degrade_whole_container_snapshot(self):
        item = self.engine.containers[FIXTURE_ID]
        item["State"]["Health"] = None
        rows = await self.containers.snapshot()
        row = next(row for row in rows if row.get("id") == FIXTURE_ID)
        self.assertEqual(row["health"], "not_configured")
        self.assertEqual(row["resources"]["health"], "not_configured")
        inspected = await self.containers.inspect(FIXTURE_ID)
        self.assertEqual(inspected["health"], "not_configured")

    async def test_resource_rates_use_monotonic_time_across_wall_clock_changes(self):
        item = self.engine.containers[FIXTURE_ID]
        item["State"].update(Running=True, Status="running")
        first, second = self.stats(1), self.stats(2)
        second["read"] = "2025-01-01T00:00:00Z"
        self.engine.stats = AsyncMock(side_effect=[first, second])
        await self.containers.snapshot()
        self.now += 2
        resources = next(row for row in await self.containers.snapshot() if row["id"] == FIXTURE_ID)["resources"]
        self.assertEqual(resources["net_rx_bytes_per_second"], 50)
        self.assertEqual(resources["cpu_percent"], 160)
        self.assertEqual(resources["sample_time"], 1735689600)

    async def test_resources_reset_restart_fault_and_missing_cgroups_are_not_fake_zero(self):
        item = self.engine.containers[FIXTURE_ID]
        item["State"].update(Running=True)
        self.engine.stats = AsyncMock(side_effect=[self.stats(2), self.stats(1), Rejected("fault"), self.stats(3)])
        await self.containers.snapshot()
        self.now += 2
        rows = await self.containers.snapshot()
        self.assertIsNone(rows[0]["resources"]["cpu_percent"])
        self.now += 2
        rows = await self.containers.snapshot()
        self.assertEqual(rows[0]["resources"]["status"], "unknown")
        self.assertIsNone(rows[0]["resources"]["memory_bytes"])
        self.now += 2
        item["State"]["StartedAt"] = "new"
        rows = await self.containers.snapshot()
        self.assertIsNone(rows[0]["resources"]["cpu_percent"])
        sparse = self.stats(1)
        del sparse["networks"]
        sparse["blkio_stats"]["io_service_bytes_recursive"] = None
        values = Containers._stats_values(sparse)
        self.assertIsNone(values["net_rx_bytes"])
        self.assertIsNone(values["block_read_bytes"])

    async def test_snapshot_docker_hang_does_not_hide_host_and_cancels_requests(self):
        self.production()
        self.containers.ensure_inventory = AsyncMock()
        self.ops._services = AsyncMock(return_value=[])
        cancelled = asyncio.Event()

        async def hanging_list():
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
        self.engine.list = hanging_list
        self.containers.ENGINE_BATCH_TIMEOUT = 0.02
        result = await asyncio.wait_for(self.ops.dispatch("snapshot", {}), 1)
        self.assertIn("host", result)
        self.assertEqual(result["containers"][0]["status"], "unavailable")
        self.assertTrue(cancelled.is_set())
        self.assertLess(self.containers.SNAPSHOT_TIMEOUT, 30)

    async def test_engine_stats_fixed_nonstreaming_route(self):
        engine = Engine()
        engine._request = AsyncMock(return_value=self.stats(1))
        await engine.stats(FIXTURE_ID)
        engine._request.assert_awaited_once_with("GET", f"/containers/{FIXTURE_ID}/stats?stream=false&one-shot=true")
        with self.assertRaises(Rejected):
            await engine.stats("self?stream=true")

    async def test_container_restart_ack_without_changed_start_time_is_unknown(self):
        await self.ops.dispatch("container.adopt", {"id": FIXTURE_ID, "confirm": True})
        await self.ops.dispatch("container.action", {"id": FIXTURE_ID, "action": "start"})
        self.engine.action = AsyncMock()  # acknowledgement without a real restart
        result = await self.ops.dispatch("container.action", {"id": FIXTURE_ID, "action": "restart"})
        self.assertEqual(result["status"], "unknown")
        self.assertNotEqual(result.get("ok"), True)
        self.assertIn("readback", result["reason"])

    async def test_core_version_exact_option_runtime_help_and_actual_version_followup(self):
        self.ha_mutation()
        self.ops._supports = AsyncMock(return_value=True)
        result = await self.ops.dispatch("ha.action", {"target": "core", "action": "update", "version": "2026.12.0", "skip_backup": True})
        self.assertTrue(result["ok"], result)
        self.ops._supports.assert_awaited_once_with("core", "update", "version")
        self.assertEqual(self.ops.runner.run.await_args_list[1].args[0],
                         ["/usr/bin/ha", "core", "update", "--no-progress", "--raw-json", "--version", "2026.12.0"])
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(result.get("backup_state"), "skipped")
        self.ha_mutation()
        self.ops._supports.return_value = False
        result = await self.ops.dispatch("ha.action", {"target": "core", "action": "update", "version": "2026.12.0", "skip_backup": True})
        self.assertTrue(result["readonly"])
        self.ops.runner.run.assert_not_awaited()

    async def test_core_help_detection_exact_not_substring_and_cached(self):
        self.production()
        self.ops.runner.run.return_value = 'Flags:\n  --version string   Version to update to\n'
        self.assertTrue(await self.ops._supports("core", "update", "version"))
        self.assertTrue(await self.ops._supports("core", "update", "version"))
        self.ops.runner.run.assert_awaited_once_with(["/usr/bin/ha", "core", "update", "--help"], timeout=3)
        self.ops._cli_capabilities.clear()
        self.ops.runner.run.return_value = 'example --version string; --version-other string\n'
        self.assertFalse(await self.ops._supports("core", "update", "version"))

    async def test_ha_exact_per_action_schema_rejects_pins_extra_options_and_bad_slugs(self):
        self.production()
        cases = [{"target": "supervisor", "action": "update", "version": "2026.12.0"},
                 {"target": "core", "action": "restart", "version": "2026.12.0"},
                 {"target": "core", "action": "update", "version": "2026.12.0;id"},
                 {"target": "core", "action": "update", "version": "--help"},
                 {"target": "core", "action": "info", "options": {}},
                 {"target": "addon", "action": "update", "slug": "core_ssh", "version": "1.2.3;id"},
                 {"target": "addon", "action": "restart", "slug": "self"},
                 {"target": "addon", "action": "update", "slug": "--help"},
                 {"target": "addon", "action": "restart"},
                 {"target": "core", "action": "options", "options": {"watchdog": "yes"}},
                 {"target": "core", "action": "options", "options": {"image": "evil"}}]
        for params in cases:
            with self.subTest(params=params):
                result = await self.ops.dispatch("ha.action", params)
                self.assertFalse(result["ok"], result)
        self.ops.runner.run.assert_not_awaited()

    async def test_supervisor_stable_update_fixed_no_pin_and_nonstable_denied(self):
        self.ha_mutation("supervisor")
        result = await self.ops.dispatch("ha.action", {"target": "supervisor", "action": "update"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.ops.runner.run.await_args_list[1].args[0], Operations.HA_ACTIONS[("supervisor", "update")])
        before, _ = self.ha_mutation("supervisor")
        before["channel"] = "beta"
        self.ops.runner.run = AsyncMock(return_value=json.dumps({"result": "ok", "data": before}))
        result = await self.ops.dispatch("ha.action", {"target": "supervisor", "action": "update"})
        self.assertTrue(result["readonly"])
        self.assertEqual(self.ops.runner.run.await_count, 1)

    async def test_ha_update_or_restart_no_fake_success_followup_and_queued(self):
        for action, fault in (("update", "old-version"), ("restart", "old-start"), ("update", "queued"), ("restart", "timeout")):
            with self.subTest(action=action, fault=fault):
                before, after = self.ha_mutation()
                if fault == "old-version":
                    self.ops.runner.run = AsyncMock(side_effect=[json.dumps({"result": "ok", "data": before}),
                                                                 '{"result":"ok","data":{}}',
                                                                 json.dumps({"result": "ok", "data": before})])
                elif fault == "old-start":
                    self.ops._managed_state = AsyncMock(return_value={"Running": True, "StartedAt": "old"})
                elif fault == "queued":
                    self.ops.runner.run = AsyncMock(side_effect=[json.dumps({"result": "ok", "data": before}),
                                                                 '{"result":"ok","data":{"request_queued":true}}'])
                else:
                    self.ops.runner.run = AsyncMock(side_effect=[json.dumps({"result": "ok", "data": before}), TimeoutError()])
                # The automatic pre-update backup has its own tests; these faults target the followup.
                result = await self.ops.dispatch("ha.action", {"target": "core", "action": action,
                                                               **({"skip_backup": True} if action == "update" else {})})
                self.assertEqual(result["status"], "unknown", result)
                self.assertNotEqual(result.get("ok"), True)
                self.assertTrue(result["reason"])

    async def test_supervisor_existing_unit_recovery_when_ha_docker_offline_is_unknown(self):
        self.production()
        self.ops.runner.run = AsyncMock(side_effect=["loaded\n", "", ""])
        self.ops._cli_data = AsyncMock(side_effect=Rejected("HA offline"))
        result = await self.ops.dispatch("ha.action", {"target": "supervisor", "action": "restart"})
        self.assertEqual(result["status"], "unknown", result)
        self.assertNotEqual(result.get("ok"), True)
        self.ops.runner.run.assert_any_await(["/usr/bin/systemctl", "reset-failed", "haos-supervisor.service"], timeout=5)
        self.ops.runner.run.assert_any_await(["/usr/bin/systemctl", "restart", "haos-supervisor.service"], timeout=60)
        self.assertEqual(self.engine.calls, [])

    async def test_supervisor_failed_unit_exposes_restart_repair_action(self):
        self.production()
        self.ops._cli_data = AsyncMock(side_effect=Rejected("HA offline"))
        async def run(argv, timeout=15):
            if argv[0] == "/usr/bin/systemctl":
                return "failed\n" if argv[-1] == "haos-supervisor.service" else "active\n"
            raise AssertionError(argv)
        self.ops.runner.run = AsyncMock(side_effect=run)
        services = {item["id"]: item for item in await self.ops._services()}
        self.assertEqual(services["core"]["status"], "unavailable")
        self.assertEqual(services["supervisor"]["status"], "failed")
        self.assertEqual(services["supervisor"]["actions"], ["restart"])
        async def active_run(argv, timeout=15):
            if argv[0] == "/usr/bin/systemctl":
                return "active\n"
            raise AssertionError(argv)
        self.ops.runner.run = AsyncMock(side_effect=active_run)
        services = {item["id"]: item for item in await self.ops._services()}
        self.assertEqual(services["supervisor"]["actions"], ["info", "restart", "update", "repair"])

    async def test_supervisor_repair_declared_only_when_active_and_proven_by_followup_health(self):
        self.production()
        info = {"version": "2026.12.4", "version_latest": "2026.12.4", "channel": "stable", "healthy": True}
        self.ops._managed_state = AsyncMock(return_value={"Running": True, "StartedAt": "same", "Health": {"Status": "healthy"}})
        self.ops.runner.run = AsyncMock(side_effect=[json.dumps({"result": "ok", "data": info}),
                                                     '{"result":"ok","data":{}}',
                                                     json.dumps({"result": "ok", "data": info})])
        result = await self.ops.dispatch("ha.action", {"target": "supervisor", "action": "repair"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.ops.runner.run.await_args_list[1].args[0], Operations.HA_ACTIONS[("supervisor", "repair")])
        self.assertEqual(result["reason"], "public CLI and actual Engine followup verified")
        for fault in ("unhealthy", "queued", "cli-rejected"):
            with self.subTest(fault=fault):
                self.ops._managed_state = AsyncMock(return_value={"Running": True, "StartedAt": "same"})
                cli_reply = {"unhealthy": '{"result":"ok","data":{}}',
                             "queued": json.dumps({"result": "ok", "data": {"request_queued": True}}),
                             "cli-rejected": json.dumps({"result": "error", "message": "cli secret detail"})}[fault]
                self.ops.runner.run = AsyncMock(side_effect=[json.dumps({"result": "ok", "data": info}), cli_reply,
                                                             json.dumps({"result": "ok", "data": {**info, "healthy": False}})])
                result = await self.ops.dispatch("ha.action", {"target": "supervisor", "action": "repair"})
                self.assertNotEqual(result.get("ok"), True, result)
                self.assertNotIn("cli secret detail", json.dumps(result))
                self.assertNotEqual(result.get("status"), "running")

    async def test_supervisor_restart_waits_for_readiness_after_reset_failed(self):
        self.production()
        self.ops.SUPERVISOR_RESTART_WAIT = 2
        self.ops.runner.run = AsyncMock(side_effect=["loaded\n", "", ""])
        self.ops._cli_data = AsyncMock(side_effect=[Rejected("starting"), Rejected("starting"),
                                                    {"version": "2026.12.4", "healthy": True}])
        self.ops._managed_state = AsyncMock(return_value={"Running": True, "Status": "running", "StartedAt": "new"})
        with patch("haos_manager.operations.asyncio.sleep", new_callable=AsyncMock) as sleep:
            result = await self.ops.dispatch("ha.action", {"target": "supervisor", "action": "restart"})
        self.assertTrue(result["ok"], result)
        sleep.assert_awaited()
        self.assertEqual([call.args[0] for call in self.ops.runner.run.await_args_list], [
            ["/usr/bin/systemctl", "show", "--property=LoadState", "--value", "haos-supervisor.service"],
            ["/usr/bin/systemctl", "reset-failed", "haos-supervisor.service"],
            ["/usr/bin/systemctl", "restart", "haos-supervisor.service"],
        ])

    async def test_supervisor_restart_unhealthy_followup_not_success(self):
        self.production()
        self.ops.runner.run = AsyncMock(side_effect=["loaded\n", "", ""])
        self.ops._cli_data = AsyncMock(return_value={"version": "2026.12.0", "healthy": False})
        self.ops._managed_state = AsyncMock(side_effect=[{"Running": True, "StartedAt": "old"},
                                                         {"Running": True, "StartedAt": "new"}])
        result = await self.ops.dispatch("ha.action", {"target": "supervisor", "action": "restart"})
        self.assertEqual(result["status"], "unknown")
        self.ops.runner.run.assert_any_await(["/usr/bin/systemctl", "restart", "haos-supervisor.service"], timeout=60)

    async def test_addon_public_status_logs_update_and_options_blocked_without_api_bypass(self):
        self.ha_mutation()
        result = await self.ops.dispatch("ha.action", {"target": "addon", "action": "update", "slug": "core_ssh"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.ops.runner.run.await_args_list[1].args[0],
                         ["/usr/bin/ha", "addons", "update", "core_ssh", "--no-progress", "--raw-json"])
        self.ops.runner.run = AsyncMock(return_value='{"result":"ok","data":{"version":"2026.12.0","options":{"other":"synthetic-private"}}}')
        self.ops._managed_state = AsyncMock(return_value={"Running": True, "Status": "running"})
        result = await self.ops.dispatch("ha.action", {"target": "addon", "action": "status", "slug": "core_ssh"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["options"], "***")
        self.assertNotIn("synthetic-private", json.dumps(result))
        self.ops.runner.run = AsyncMock(return_value='line1\ntoken=synthetic\nline3\n')
        result = await self.ops.dispatch("ha.action", {"target": "addons", "action": "logs", "slug": "core_ssh", "lines": 2})
        self.assertEqual(result["lines"], ["token=***", "line3"])
        self.assertEqual(self.ops.runner.run.call_args.args[0],
                         ["/usr/bin/ha", "addons", "logs", "core_ssh", "--no-progress", "--lines=2"])
        self.ops.runner.run.reset_mock()
        result = await self.ops.dispatch("ha.action", {"target": "addon", "action": "options", "slug": "core_ssh", "options": {}})
        self.assertTrue(result["readonly"])
        self.assertIn("no addons options", result["reason"])
        self.ops.runner.run.assert_not_awaited()

    async def test_addon_list_and_lifecycle_use_public_cli_and_verify_engine(self):
        self.production()
        self.ops.runner.run = AsyncMock(return_value=json.dumps({"result": "ok", "data": {"addons": [
            {"name": "SSH", "slug": "core_ssh", "version": "17.0.0", "state": "started", "options": {"secret_key": "synthetic-private"}}]}}))
        result = await self.ops.dispatch("ha.action", {"target": "addon", "action": "list"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["addons"][0]["options"], "***")
        self.assertNotIn("synthetic-private", json.dumps(result))
        self.assertEqual(self.ops.runner.run.call_args.args[0],
                         ["/usr/bin/ha", "addons", "--no-progress", "--raw-json"])
        cases = {
            "start": ({"version": "17.0.0"}, {"Running": False}, {"Running": True, "Status": "running"}),
            "stop": ({"version": "17.0.0"}, {"Running": True}, {"Running": False, "Status": "exited"}),
            "restart": ({"version": "17.0.0"}, {"Running": True, "StartedAt": "old"},
                        {"Running": True, "Status": "running", "StartedAt": "new"}),
            "update": ({"version": "17.0.0", "version_latest": "17.1.0"}, {"Running": True, "StartedAt": "old"},
                       {"Running": True, "Status": "running", "StartedAt": "new"}),
        }
        for action, (before, old_state, new_state) in cases.items():
            with self.subTest(action=action):
                after = {**before, "version": "17.1.0"} if action == "update" else before
                self.ops._managed_state = AsyncMock(side_effect=[old_state, new_state])
                self.ops.runner.run = AsyncMock(side_effect=[json.dumps({"result": "ok", "data": before}),
                                                             json.dumps({"result": "ok", "data": {}}),
                                                             json.dumps({"result": "ok", "data": after})])
                result = await self.ops.dispatch("ha.action", {"target": "addon", "action": action, "slug": "core_ssh"})
                self.assertTrue(result["ok"], result)
                self.assertEqual(self.ops.runner.run.await_args_list[1].args[0],
                                 ["/usr/bin/ha", "addons", action, "core_ssh", "--no-progress", "--raw-json"])
        self.ops.runner.run.reset_mock()
        result = await self.ops.dispatch("ha.action", {"target": "addon", "action": "remove", "slug": "core_ssh"})
        self.assertTrue(result["readonly"])
        self.ops.runner.run.assert_not_awaited()

    async def test_fixture_addon_list_exposes_known_slugs_without_host_commands(self):
        result = await self.ops.dispatch("ha.action", {"target": "addon", "action": "list"})
        self.assertTrue(result["ok"], result)
        self.assertEqual([item["slug"] for item in result["data"]["addons"]], ["core_ssh", "core_configurator"])

    async def test_core_fixed_boolean_options_followup_matches_exact_schema(self):
        self.ha_mutation()
        self.ops._cli_data = AsyncMock(side_effect=[{"version": "2026.12.0"}, {},
                                                   {"version": "2026.12.0", "watchdog": True, "boot": False}])
        result = await self.ops.dispatch("ha.action", {"target": "core", "action": "options", "options": {"boot": False, "watchdog": True}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.ops._cli_data.await_args_list[1].args[0],
                         ["/usr/bin/ha", "core", "options", "--no-progress", "--raw-json", "--boot=false", "--watchdog=true"])

    async def test_ha_rejected_json_propagates_failure_and_no_engine_mutation(self):
        self.production()
        self.ops.runner.run.return_value = '{"result":"error","message":"synthetic-secret"}'
        result = await self.ops.dispatch("ha.action", {"target": "core", "action": "check"})
        self.assertFalse(result["ok"])
        self.assertNotIn("synthetic-secret", json.dumps(result))
        self.assertEqual(self.engine.calls, [])

    @staticmethod
    def ota_status(pending=None, current="18.5.0.1"):
        return {"current_version": current, "checked_at": "2026-12-09T00:00:00Z", "candidate": None,
                "status": "no_eligible_update", "reboot_pending_version": pending}

    async def test_ota_status_check_fixed_contract_and_legacy_dev_current(self):
        self.production()
        self.ops.ota_runner.run.return_value = json.dumps(self.ota_status(current="18.5.dev48000000000"))
        for operation, subcommand in (("ota.status", "status"), ("ota.check", "check")):
            result = await self.ops.dispatch(operation, {})
            self.assertTrue(result["ok"], result)
            self.assertFalse(result["automatic_reboot"])
            self.assertEqual(self.ops.ota_runner.run.call_args.args[0], [Operations.OTA_BINARY, subcommand])
        self.ops.runner.run.assert_not_awaited()
        self.ops._ota_install.assert_not_awaited()

    async def test_ota_install_explicit_confirmation_pending_readback_sharedlock_no_reboot(self):
        self.production()
        self.ops.ota_runner.run.return_value = json.dumps(self.ota_status(pending="18.5.0.2"))
        result = await self.ops.dispatch("ota.install", {"version": "18.5.0.2", "confirm": True, "skip_backup": True})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "installed_pending_reboot")
        self.assertEqual(result["shared_lock"], "/run/supervisor/rock5b-update.lock")
        self.assertFalse(result["automatic_reboot"])
        self.ops._ota_install.assert_awaited_once_with("18.5.0.2")
        self.ops.ota_runner.run.assert_awaited_once_with([Operations.OTA_BINARY, "status"], timeout=5)
        self.ops.runner.run.assert_not_awaited()
        self.assertEqual(self.engine.calls, [])

    async def test_ota_invalid_schema_version_confirmation_and_nonroot_never_spawns(self):
        self.production()
        cases = [{"version": "18.5.0.2", "confirm": False}, {"version": "18.5.0.2", "confirm": "yes"},
                 {"version": "18.5.0.2;id", "confirm": True}, {"version": "18.5.0.0", "confirm": True},
                 {"version": "18.5.0.65536", "confirm": True}, {"version": "18.5", "confirm": True},
                 {"version": "18.5.0.2", "confirm": True, "reboot": True}]
        for params in cases:
            self.assertFalse((await self.ops.dispatch("ota.install", params))["ok"])
        with patch("haos_manager.operations.os.geteuid", return_value=1000):
            result = await self.ops.dispatch("ota.install", {"version": "18.5.0.2", "confirm": True, "skip_backup": True})
            self.assertTrue(result["readonly"])
        self.ops._ota_install.assert_not_awaited()
        self.ops.ota_runner.run.assert_not_awaited()

    async def test_ota_install_mismatched_missing_pending_or_timeout_never_success(self):
        self.production()
        for pending in (None, "18.5.0.3"):
            self.ops.ota_runner.run.return_value = json.dumps(self.ota_status(pending=pending))
            result = await self.ops.dispatch("ota.install", {"version": "18.5.0.2", "confirm": True, "skip_backup": True})
            self.assertEqual(result["status"], "unknown", result)
            self.assertNotEqual(result.get("ok"), True)
        self.ops._ota_install.side_effect = TimeoutError()
        result = await self.ops.dispatch("ota.install", {"version": "18.5.0.2", "confirm": True, "skip_backup": True})
        self.assertEqual(result["status"], "unknown")
        self.ops._ota_install.side_effect = None
        self.ops.ota_runner.run.side_effect = Rejected("unavailable")
        result = await self.ops.dispatch("ota.install", {"version": "18.5.0.2", "confirm": True, "skip_backup": True})
        self.assertEqual(result["status"], "unknown")

    async def test_ota_fixed_install_stdin_and_secret_free_environment(self):
        # Disposable process double: no real executable, Docker, host or RAUC.
        self.ops.fixture = False
        output, error = asyncio.StreamReader(), asyncio.StreamReader()
        output.feed_data(b"installed; explicit reboot required\n")
        output.feed_eof()
        error.feed_eof()
        stdin = types.SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock())
        proc = types.SimpleNamespace(stdin=stdin, stdout=output, stderr=error,
                                     wait=AsyncMock(return_value=0), returncode=0, pid=123456)
        with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=proc) as spawn, \
                patch.dict(os.environ, {"SUPERVISOR_TOKEN": "synthetic-do-not-inherit", "HTTP_PROXY": "http://invalid"}):
            await self.ops._ota_install("18.5.0.2")
        self.assertEqual(spawn.call_args.args, (Operations.OTA_BINARY, "install", "18.5.0.2"))
        stdin.write.assert_called_once_with(b"18.5.0.2\n")
        stdin.close.assert_called_once()
        self.assertNotIn("SUPERVISOR_TOKEN", spawn.call_args.kwargs["env"])
        self.assertNotIn("HTTP_PROXY", spawn.call_args.kwargs["env"])
        self.assertNotIn("prepare", spawn.call_args.args)

    async def test_ota_install_cancellation_terminates_process_group(self):
        output, error = asyncio.StreamReader(), asyncio.StreamReader()
        stdin = types.SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock())
        entered = asyncio.Event()
        proc = types.SimpleNamespace(stdin=stdin, stdout=output, stderr=error, returncode=None, pid=123456)

        async def wait():
            entered.set()
            if proc.returncode is None:
                await asyncio.Future()
            return proc.returncode
        proc.wait = wait
        def kill(pid, sig):
            self.assertEqual(pid, proc.pid)
            proc.returncode = -9
        with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=proc), \
                patch("haos_manager.operations.os.killpg", side_effect=kill) as killed:
            task = asyncio.create_task(self.ops._ota_install("18.5.0.2"))
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        killed.assert_called_once()
        self.assertEqual(proc.returncode, -9)

    async def test_tasks_returned_false_failure_unknown_not_success(self):
        from haos_manager.tasks import Tasks
        for result, expected in (({"ok": False, "reason": "CLI refused"}, "failure"),
                                 ({"status": "unknown", "reason": "queued"}, "unknown"),
                                 ({"ok": True}, "success")):
            task = Tasks.__new__(Tasks)
            task.entries = {"fixture": {"status": "submitted", "operation": "ha.action"}}
            task.lock, task.save, task.audit = asyncio.Lock(), Mock(), Mock()
            await task.run("fixture", AsyncMock(return_value=result))
            self.assertEqual(task.entries["fixture"]["status"], expected)
            task.audit.assert_called_once_with("ha.action", expected == "success")

    async def test_inventory_manager_backups_not_misidentified_as_ha_owned(self):
        self.inventory()
        self.engine.containers[FIXTURE_ID]["Name"] = "/rock5b-backup-fixture"
        result = await self.ops.dispatch("inventory.refresh", {})
        self.assertTrue(result["ok"], result)
        self.assertNotIn(FIXTURE_ID, self.containers._inventory()[0])
        self.assertTrue(self.containers.managed_metadata(self.engine.containers[FIXTURE_ID]))
        self.engine.containers[FIXTURE_ID]["Config"]["Labels"]["io.hass.type"] = "addon"
        self.assertTrue((await self.ops.dispatch("inventory.refresh", {}))["ok"])
        self.assertIn(FIXTURE_ID, self.containers._inventory()[0])

    async def test_ota_check_invalid_output_and_failed_helper_are_failures(self):
        self.production()
        for output in ('', '{}', '{"status":"update_available"}', 'not JSON'):
            self.ops.ota_runner.run.return_value = output
            result = await self.ops.dispatch("ota.check", {})
            self.assertFalse(result["ok"])
        for failure in (Rejected("helper failure"), OSError("spawn failed"), ValueError("bad response")):
            self.ops._ota_install.side_effect = failure
            result = await self.ops.dispatch("ota.install", {"version": "18.5.0.2", "confirm": True, "skip_backup": True})
            self.assertEqual(result["status"], "unknown", result)
            self.assertNotEqual(result.get("ok"), True)


    async def test_url_ota_validation_and_fixture_contract(self):
        good = "https://github.com/kylin7226/HAOS-CN/releases/download/rock5b-dev/rock5b.raucb"
        sha = "a" * 64
        result = await self.ops.dispatch("ota.url_install", {
            "url": good, "sha256": sha, "version": "18.5.dev20261222", "confirm": True})
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["fixture"])
        self.assertFalse(result["automatic_reboot"])
        self.assertEqual(result["status"], "installed_pending_reboot")
        bad_cases = [
            {"url": "http://github.com/x.raucb"},
            {"url": "https://127.0.0.1/x.raucb"},
            {"url": "https://10.0.0.1/x.raucb"},
            {"url": "https://[::1]/x.raucb"},
            {"url": "https://user:pass@github.com/x.raucb"},
            {"url": "https://github.com:444/x.raucb"},
            {"url": "https://github.com/x.raucb#fragment"},
            {"url": "https://localhost/x.raucb"},
            {"url": "https://service.local/x.raucb"},
            {"sha256": "z" * 64},
            {"version": "18.5.0;id"},
            {"version": "18.5.dev;id"},
            {"confirm": False},
        ]
        for change in bad_cases:
            params = {"url": good, "sha256": sha, "version": "18.5.dev20261222", "confirm": True, **change}
            with self.subTest(change=change):
                denied = await self.ops.dispatch("ota.url_install", params)
                self.assertFalse(denied.get("ok"), denied)
                self.assertTrue(denied.get("disabled"), denied)
        self.assertIsNone(Operations._public_https_url("https://github.com./x.raucb")[2])

    async def test_url_ota_dns_fake_ip_answers_are_allowed_but_private_answers_are_not(self):
        async def answers(*items):
            with patch.object(asyncio.BaseEventLoop, "getaddrinfo", AsyncMock(
                    side_effect=[[(None, None, None, "", (item, 443))] for item in items])):
                for item in items:
                    await Operations._resolve_public("github.com", None)
        # LAN transparent proxies answer public names from the RFC 2544 benchmarking range.
        await answers("198.18.0.26", "198.19.6.57", "140.82.121.4", "2606:50c0:8000::154")
        for private in ("192.168.1.1", "10.0.0.1", "127.0.0.1", "169.254.169.254", "::1", "fe80::1", "fc00::1"):
            with self.subTest(private=private), self.assertRaises(Rejected):
                with patch.object(asyncio.BaseEventLoop, "getaddrinfo", AsyncMock(
                        return_value=[(None, None, None, "", (private, 443))])):
                    await Operations._resolve_public("github.com", None)
        with self.assertRaises(Rejected):  # a literal fake-IP URL is still not a public address
            Operations._public_https_url("https://198.18.0.26/a.raucb")
        # A public answer next to a private one is still a private answer.
        with self.assertRaises(Rejected):
            with patch.object(asyncio.BaseEventLoop, "getaddrinfo", AsyncMock(return_value=[
                    (None, None, None, "", ("140.82.121.4", 443)), (None, None, None, "", ("10.0.0.1", 443))])):
                await Operations._resolve_public("github.com", None)

    async def test_url_ota_redirect_hops_are_validated_like_the_first_url(self):
        self.assertEqual(Operations._head_response(
            b"HTTP/2 302 \r\ncontent-type: text/html\r\nlocation: https://release-assets.githubusercontent.com/a?sig=1\r\n"),
            (302, "https://release-assets.githubusercontent.com/a?sig=1"))
        self.assertEqual(Operations._head_response(
            b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 3\r\n"), (200, None))
        self.assertEqual(Operations._head_response(b"garbage"), (None, None))
        start = "https://github.com/o/r/releases/download/t/a.raucb"
        cdn = "https://release-assets.githubusercontent.com/asset?sig=1"
        hops = AsyncMock(side_effect=[(302, cdn), (200, None)])
        with patch.object(Operations, "_resolve_public", AsyncMock()) as resolve, \
             patch.object(Operations, "_curl_head", hops):
            self.assertEqual(await self.ops._ota_final_url(start), cdn)
        self.assertEqual([call.args[0] for call in hops.await_args_list], [start, cdn])
        resolve.assert_awaited_once()
        self.assertEqual(resolve.await_args.args[0], "release-assets.githubusercontent.com")
        # Relative locations resolve against the current hop.
        with patch.object(Operations, "_resolve_public", AsyncMock()), \
             patch.object(Operations, "_curl_head", AsyncMock(side_effect=[(302, "/cdn/a.raucb"), (200, None)])):
            self.assertEqual(await self.ops._ota_final_url("https://github.com/o/r/releases/download/t/a.raucb"),
                             "https://github.com/cdn/a.raucb")
        for location in ("http://192.168.1.1/a.raucb", "https://10.0.0.1/a.raucb", "https://[::1]/a.raucb",
                         "https://user:pw@github.com/a.raucb", "https://service.local/a.raucb", "https://github.com:444/a.raucb"):
            with self.subTest(location=location), self.assertRaises(Rejected):
                with patch.object(Operations, "_curl_head", AsyncMock(return_value=(302, location))):
                    await self.ops._ota_final_url(start)
        with self.assertRaises(Rejected):  # redirect loop / too many hops
            with patch.object(Operations, "_resolve_public", AsyncMock()), \
                 patch.object(Operations, "_curl_head", AsyncMock(return_value=(302, cdn))):
                await self.ops._ota_final_url(start)
        for answer in ((404, None), (None, "https://x.invalid/"), (500, None), (302, None)):
            with self.subTest(answer=answer), self.assertRaises(Rejected):
                with patch.object(Operations, "_curl_head", AsyncMock(return_value=answer)):
                    await self.ops._ota_final_url(start)
        with self.assertRaises(Rejected):  # curl itself failed
            with patch.object(Operations, "_curl_head", AsyncMock(side_effect=Rejected("unreachable"))):
                await self.ops._ota_final_url(start)

    async def test_backups_fixture_and_production_unknown_contract(self):
        listed = await self.ops.dispatch("backups.list", {})
        self.assertTrue(listed["ok"], listed)
        self.assertEqual(len(listed["backups"]), 2)
        created = await self.ops.dispatch("backups.create", {
            "name": "test backup", "confirm": True, "addons": ["core_ssh"], "folders": ["homeassistant"]})
        self.assertTrue(created["ok"], created)
        self.assertEqual(created["type"], "partial")
        for operation in ("backups.restore", "backups.remove"):
            result = await self.ops.dispatch(operation, {"slug": "fixture-full", "confirm": True})
            self.assertTrue(result["ok"], result)
            denied = await self.ops.dispatch(operation, {"slug": "fixture-full", "confirm": False})
            self.assertTrue(denied.get("disabled"), denied)
        denied = await self.ops.dispatch("backups.create", {
            "name": "bad", "confirm": True, "folders": ["etc"]})
        self.assertFalse(denied.get("ok"), denied)
        # Supervisor 不接受 "config"；它报告的目录名是 homeassistant/share/media/ssl/addons/local。
        denied = await self.ops.dispatch("backups.create", {
            "name": "bad", "confirm": True, "folders": ["config"]})
        self.assertFalse(denied.get("ok"), denied)
        denied = await self.ops.dispatch("backups.restore", {"slug": "../bad", "confirm": True})
        self.assertFalse(denied.get("ok"), denied)

        self.production()
        self.ops._supports = AsyncMock(return_value=True)
        # 已安装 CLI 同步等待任务后同时返回 job_id 与 slug；只有备份列表里出现该 slug 才算创建完成。
        self.ops._cli_data = AsyncMock(side_effect=[
            {"slug": "prod-full", "job_id": "job-1"}, {"backups": [{"slug": "prod-full"}]},
            {"slug": "prod-lost", "job_id": "job-2"}, {"backups": [{"slug": "prod-full"}]},
            {"request_queued": True}, {"request_queued": True}])
        created = await self.ops.dispatch("backups.create", {"name": "prod", "confirm": True})
        self.assertTrue(created["ok"], created)
        self.assertEqual(created["slug"], "prod-full")
        self.assertEqual(created["data"]["job_id"], "job-1")
        listed_missing = await self.ops.dispatch("backups.create", {"name": "prod-lost", "confirm": True})
        self.assertEqual(listed_missing["status"], "unknown")
        self.assertEqual(listed_missing["slug"], "prod-lost")
        queued = await self.ops.dispatch("backups.create", {"name": "prod2", "confirm": True})
        self.assertEqual(queued["status"], "unknown")
        self.ops._cli_data = AsyncMock(side_effect=TimeoutError())
        restored = await self.ops.dispatch("backups.restore", {"slug": "prod-full", "confirm": True})
        self.assertEqual(restored["status"], "unknown")
        self.assertEqual(restored["slug"], "prod-full")

    async def test_backups_restore_follows_supervisor_job_and_core_readback(self):
        self.production()
        argvs = []
        detail = {"slug": "prod-part", "type": "partial", "homeassistant": "2026.12.3",
                  "folders": [{"name": "share"}, {"name": "ssl"}], "addons": [{"slug": "core_ssh"}]}
        jobs = {"jobs": [{"uuid": "a" * 32, "done": False, "errors": []}]}
        core = {"version": "2026.12.3", "healthy": True}

        async def cli(argv, timeout=5):
            argvs.append(list(argv))
            head = argv[:3]
            if head == ["/usr/bin/ha", "backups", "info"]:
                return dict(detail)
            if head == ["/usr/bin/ha", "backups", "restore"]:
                return {"job_id": "a" * 32}
            if head == ["/usr/bin/ha", "jobs", "info"]:
                return dict(jobs)
            if head == ["/usr/bin/ha", "core", "info"]:
                return dict(core)
            raise Rejected("unexpected argv")

        self.ops._cli_data = cli
        self.ops._managed_state = AsyncMock(return_value={"Running": True, "Restarting": False,
                                                          "Health": {"Status": "healthy"}})

        async def finish_job(_seconds):
            jobs["jobs"] = [{"uuid": "a" * 32, "done": True, "errors": []}]

        with patch("haos_manager.operations.os.geteuid", return_value=0), \
                patch("asyncio.sleep", AsyncMock(side_effect=finish_job)):
            restored = await self.ops.dispatch("backups.restore", {"slug": "prod-part", "confirm": True})
        self.assertTrue(restored["ok"], restored)
        self.assertEqual(restored["status"], "restored")
        self.assertEqual(restored["folders"], ["homeassistant", "share", "ssl"])
        self.assertEqual(restored["addons"], ["core_ssh"])
        self.assertTrue(restored["core_running"])
        self.assertEqual(restored["core_version"], "2026.12.3")
        self.assertEqual(argvs[0], ["/usr/bin/ha", "backups", "info", "prod-part", "--no-progress", "--raw-json"])
        self.assertEqual(argvs[1], ["/usr/bin/ha", "backups", "restore", "prod-part",
                                    "--folders", "homeassistant", "--folders", "share", "--folders", "ssl",
                                    "--app", "core_ssh", "--no-progress", "--raw-json"])

        # A finished job with errors is a definite failure, not an unknown outcome.
        jobs["jobs"] = [{"uuid": "a" * 32, "done": True,
                        "errors": [{"type": "BackupInvalidError", "message": "prod-part is only a partial backup!"}]}]
        argvs.clear()
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            failed = await self.ops.dispatch("backups.restore", {"slug": "prod-part", "confirm": True})
        self.assertFalse(failed["ok"], failed)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["errors"][0]["type"], "BackupInvalidError")
        self.assertIn("BackupInvalidError", failed["reason"])
        self.assertNotIn("core", " ".join(str(argv) for argv in argvs[2:]))  # no Core wait after a failed job

        # The job never finishes within the window: report timeout and never claim success.
        jobs["jobs"] = [{"uuid": "a" * 32, "done": False, "errors": []}]
        with patch("haos_manager.operations.os.geteuid", return_value=0), \
                patch.object(Operations, "RESTORE_WAIT", 0):
            timed_out = await self.ops.dispatch("backups.restore", {"slug": "prod-part", "confirm": True})
        self.assertFalse(timed_out["ok"], timed_out)
        self.assertEqual(timed_out["status"], "timeout")

        # Full backups restore everything without folder or add-on flags.
        detail.update({"type": "full", "homeassistant": "2026.12.3", "folders": [], "addons": []})
        jobs["jobs"] = [{"uuid": "a" * 32, "done": True, "errors": []}]
        argvs.clear()
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            restored = await self.ops.dispatch("backups.restore", {"slug": "prod-part", "confirm": True})
        self.assertEqual(restored["status"], "restored")
        self.assertEqual(argvs[1], ["/usr/bin/ha", "backups", "restore", "prod-part", "--no-progress", "--raw-json"])

        # A synchronous CLI rejection queued nothing.
        self.ops._cli_data = AsyncMock(side_effect=[dict(detail), Rejected("HA CLI rejected operation")])
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            rejected = await self.ops.dispatch("backups.restore", {"slug": "prod-part", "confirm": True})
        self.assertFalse(rejected["ok"], rejected)
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("未提交任何任务", rejected["reason"])

    async def test_backups_restore_core_readback_uses_installed_core_info_schema(self):
        self.production()
        jobs = {"jobs": [{"uuid": "a" * 32, "done": True, "errors": []}]}
        core = {"version": "2026.12.3"}  # the installed `ha core info` carries no health flag

        async def cli(argv, timeout=5):
            head = argv[:3]
            if head == ["/usr/bin/ha", "backups", "info"]:
                return {"slug": "prod-part", "type": "partial", "homeassistant": "2026.12.3", "folders": [], "addons": []}
            if head == ["/usr/bin/ha", "backups", "restore"]:
                return {"job_id": "a" * 32}
            if head == ["/usr/bin/ha", "jobs", "info"]:
                return dict(jobs)
            if head == ["/usr/bin/ha", "core", "info"]:
                return dict(core)
            raise Rejected("unexpected argv")

        running = {"Running": True, "Restarting": False, "Health": {"Status": "healthy"}}
        self.ops._cli_data = cli
        self.ops._managed_state = AsyncMock(return_value=running)
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            restored = await self.ops.dispatch("backups.restore", {"slug": "prod-part", "confirm": True})
        self.assertTrue(restored["ok"], restored)
        self.assertEqual(restored["status"], "restored")
        self.assertTrue(restored["core_running"])
        self.assertEqual(restored["core_version"], "2026.12.3")
        self.assertIn("Core 容器已重新运行且 CLI 可读", restored["reason"])

        # A false health flag or a Core container that is not running yet is reported as not ready.
        for info, state in (({"version": "2026.12.3", "healthy": False}, running),
                            ({"version": "2026.12.3"}, {"Running": False, "Restarting": True,
                                                       "Health": {"Status": "starting"}})):
            core.clear()
            core.update(info)
            self.ops._managed_state = AsyncMock(return_value=state)
            with patch("haos_manager.operations.os.geteuid", return_value=0), \
                    patch.object(Operations, "RESTORE_WAIT", 0), patch.object(Operations, "RESTORE_CORE_WAIT", 0), \
                    patch("asyncio.sleep", AsyncMock()):
                pending = await self.ops.dispatch("backups.restore", {"slug": "prod-part", "confirm": True})
            self.assertTrue(pending["ok"], pending)
            self.assertEqual(pending["status"], "restored")
            self.assertFalse(pending["core_running"])
            self.assertIn("尚未重新运行", pending["reason"])

    async def test_service_power_diagnostics_and_addon_contracts(self):
        self.assertTrue((await self.ops.dispatch("service.action", {
            "name": "docker", "action": "restart", "confirm": True}))["ok"])
        denied = await self.ops.dispatch("service.action", {
            "name": "docker", "action": "restart", "confirm": False})
        self.assertFalse(denied.get("ok"), denied)
        self.assertTrue((await self.ops.dispatch("host.power", {
            "action": "reboot", "confirm": True}))["ok"])
        denied = await self.ops.dispatch("host.power", {"action": "reboot"})
        self.assertFalse(denied.get("ok"), denied)
        diag = await self.ops.dispatch("diagnostics.read", {"section": "overview"})
        self.assertTrue(diag["ok"], diag)
        self.assertTrue(diag["fixture"])
        denied = await self.ops.dispatch("diagnostics.read", {"section": "secrets"})
        self.assertFalse(denied.get("ok"), denied)
        install = await self.ops.dispatch("ha.action", {
            "target": "addons", "action": "install", "slug": "core_ssh", "confirm": True})
        self.assertTrue(install["ok"], install)
        denied = await self.ops.dispatch("ha.action", {
            "target": "addons", "action": "install", "slug": "core_ssh"})
        self.assertFalse(denied.get("ok"), denied)

        self.production()
        self.ops.runner.run = AsyncMock(side_effect=["", "active"])
        service = await self.ops.dispatch("service.action", {
            "name": "docker", "action": "restart", "confirm": True})
        self.assertTrue(service["ok"], service)
        self.assertEqual(self.ops.runner.run.await_args_list[0].args[0],
                         ["/usr/bin/systemctl", "restart", "docker.service"])
        self.ops._cli_data = AsyncMock(return_value={})
        power = await self.ops.dispatch("host.power", {"action": "shutdown", "confirm": True})
        self.assertTrue(power["ok"], power)
        self.ops._cli_data.assert_awaited_once_with(
            ["/usr/bin/ha", "host", "shutdown", "--no-progress", "--raw-json"], timeout=15)
        self.ops.__dict__.pop("_cli_data", None)

        self.production()
        self.ops._supports = AsyncMock(return_value=True)
        self.ops._managed_state = AsyncMock(side_effect=[
            {"Running": True, "StartedAt": "old"}, {"Running": True, "StartedAt": "new"}])
        before = {"version": "1.2.3", "version_latest": "1.2.4", "healthy": True}
        after = {**before, "version": "1.2.4"}
        self.ops.runner.run = AsyncMock(side_effect=[
            json.dumps({"result": "ok", "data": before}),
            json.dumps({"result": "ok", "data": {}}),
            json.dumps({"result": "ok", "data": after})])
        updated = await self.ops.dispatch("ha.action", {
            "target": "addons", "action": "update", "slug": "core_ssh", "version": "1.2.4"})
        self.assertTrue(updated["ok"], updated)
        self.assertIn("--version", self.ops.runner.run.await_args_list[1].args[0])
        self.assertEqual(self.ops.runner.run.await_args_list[1].args[0][-2:], ["--version", "1.2.4"])

        self.production()
        self.ops.runner.run = AsyncMock(side_effect=[
            Rejected("addon absent"), json.dumps({"result": "ok", "data": {}}),
            json.dumps({"result": "ok", "data": {"addons": [{"slug": "core_ssh"}]}})])
        installed = await self.ops.dispatch("ha.action", {
            "target": "addons", "action": "install", "slug": "core_ssh", "confirm": True})
        self.assertTrue(installed["ok"], installed)
        self.assertEqual(installed["status"], "installed")

    async def test_container_images_exposes_only_approved_digests(self):
        self.ops.store.write("images.json", {"arm64": [
            FIXTURE_IMAGE, "bad", "repo:tag", FIXTURE_NEW_IMAGE]})
        result = await self.ops.dispatch("container.images", {})
        self.assertTrue(result["ok"], result)
        self.assertEqual([item["reference"] for item in result["images"]],
                         [FIXTURE_IMAGE, FIXTURE_NEW_IMAGE])

class PrimitiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_log_redaction_quoted_json_auth_and_url_credentials(self):
        value = '\"token\": \"synthetic spaced token\", password=\'synthetic spaced password\' Authorization: Basic syntheticencoded https://demo:syntheticpass@example.invalid/'
        result = redact(value)
        for item in ("synthetic spaced token", "synthetic spaced password", "syntheticencoded", "syntheticpass"):
            self.assertNotIn(item, result)
        self.assertIn("***", result)
        self.assertEqual(redact({"env": {"OTHER": "synthetic"}}), {"env": "***"})

    async def test_runner_fixed_executable_argv_and_fixture_rejection(self):
        runner = Runner()
        with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock) as spawn:
            for argv in (["/bin/sh", "-c", "id"], ["/usr/bin/ha", "x" * 257], ["/usr/bin/ha", "\x00"],
                         ["/usr/bin/ha"] * 25):
                with self.assertRaises(Rejected):
                    await runner.run(argv)
            with self.assertRaises(Rejected):
                await Runner(True).run(["/usr/bin/ha", "info"])
            spawn.assert_not_awaited()

    async def test_runner_real_isolated_child_output_cap_timeout_and_no_secret_env(self):
        runner = Runner()
        runner.BINARIES = {sys.executable}  # isolated Python child, never a host control command
        with patch.dict(os.environ, {"SYNTHETIC_TEST_SECRET": "must-not-inherit", "HTTP_PROXY": "http://invalid"}):
            output = await runner.run([sys.executable, "-c", "import os; print(os.getenv('SYNTHETIC_TEST_SECRET')); print(os.getenv('HTTP_PROXY'))"])
        self.assertEqual(output, "None\nNone\n")
        runner.LIMIT = 4096
        with self.assertRaises(Rejected):
            await runner.run([sys.executable, "-c", "print('x'*100000)"])
        with self.assertRaises(TimeoutError):
            await runner.run([sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.05)
        with self.assertRaises(Rejected) as context:
            await runner.run([sys.executable, "-c", "import sys; sys.stderr.write('synthetic-password'); sys.exit(1)"])
        self.assertNotIn("synthetic-password", str(context.exception))

    async def test_runner_cancellation_terminates_isolated_child(self):
        runner = Runner()
        runner.BINARIES = {sys.executable}
        spawned = asyncio.Event()
        original = asyncio.create_subprocess_exec
        processes = []

        async def spawn(*args, **kwargs):
            proc = await original(*args, **kwargs)
            processes.append(proc)
            spawned.set()
            return proc

        with patch("asyncio.create_subprocess_exec", side_effect=spawn):
            task = asyncio.create_task(runner.run([sys.executable, "-c", "import time; time.sleep(10)"]))
            await spawned.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIsNotNone(processes[0].returncode)

    async def test_engine_fixed_routes_no_proxy_or_force(self):
        engine = Engine()
        engine._request = AsyncMock()
        await engine.remove(FIXTURE_ID)
        engine._request.assert_awaited_once_with("DELETE", f"/containers/{FIXTURE_ID}?force=false&v=false")
        engine._request.reset_mock()
        await engine.action(FIXTURE_ID, "stop")
        engine._request.assert_awaited_once_with("POST", f"/containers/{FIXTURE_ID}/stop?t=10")
        engine._request.reset_mock()
        with self.assertRaises(Rejected):
            await engine.action(FIXTURE_ID, "exec")
        with self.assertRaises(Rejected):
            await engine.inspect("../../images/json")
        engine._request.assert_not_awaited()

    async def test_engine_isolated_unix_response_framing_and_limits(self):
        with tempfile.TemporaryDirectory(prefix="engine-test-") as directory:
            address = Path(directory) / "test.sock"
            response = [b'HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{"Id":"ok"}']
            requests = []

            async def handler(reader, writer):
                requests.append(await reader.readuntil(b"\r\n\r\n"))
                writer.write(response[0])
                await writer.drain()
                writer.close()
                await writer.wait_closed()

            server = await asyncio.start_unix_server(handler, path=address)
            engine = Engine()
            # Model root-owned metadata ONLY for this disposable test socket.
            class TestSocket:
                def stat(self):
                    return types.SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=0)
                def __str__(self):
                    return str(address)
            engine.SOCKET = TestSocket()
            try:
                self.assertEqual(await engine.list(), {"Id": "ok"})
                self.assertIn(b"GET /containers/json?all=true HTTP/1.1", requests[0])
                response[0] = b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nb\r\n{"Id":"ok"}\r\n0\r\n\r\n'
                self.assertEqual(await engine.list(), {"Id": "ok"})
                for bad in (b"HTTP/1.1 200 OK\r\nContent-Length: 999999999\r\n\r\n",
                            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nTransfer-Encoding: chunked\r\n\r\n",
                            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nContent-Length: 0\r\n\r\n",
                            b"HTTP/1.1 500 Error\r\nContent-Length: 0\r\n\r\n",
                            b"garbage\r\n\r\n",
                            b"HTTP/1.1 nope OK\r\nContent-Length: 0\r\n\r\n",
                            b"\r\n\r\n"):
                    response[0] = bad
                    with self.assertRaises(Rejected):
                        await engine.list()
            finally:
                server.close()
                await server.wait_closed()

    async def test_state_fixture_never_touches_directory_and_checks_copy_isolation(self):
        store = Store(Path("/not-a-real-host-path"), fixture=True)
        value = {"env": ["synthetic"]}
        store.write("adoptions.json", value)
        value["env"].append("changed")
        self.assertEqual(store.read("adoptions.json"), {"env": ["synthetic"]})
        result = store.read("adoptions.json")
        result["env"].clear()
        self.assertEqual(store.read("adoptions.json"), {"env": ["synthetic"]})
        with self.assertRaises(Rejected):
            store.write("../evil.json", {})

    async def test_state_root_ownership_and_symlink_boundaries(self):
        with self.assertRaises(Rejected):
            Store(Path("relative"))._check()
        with tempfile.TemporaryDirectory(prefix="store-test-") as directory:
            path = Path(directory)
            with self.assertRaises(Rejected):
                Store(path)._check()  # writable /tmp ancestry is never accepted in production
            (path / "dummy").write_text("isolated")
            (path / "adoptions.json").symlink_to(path / "dummy")
            store = Store(path)
            with patch.object(store, "_check"):
                with self.assertRaises(OSError):
                    store.read("adoptions.json")
                store.write("rebuilds.json", {"backup": {"Env": ["synthetic"]}})
            self.assertEqual(stat.S_IMODE((path / "rebuilds.json").stat().st_mode), 0o600)
            self.assertEqual(json.loads((path / "rebuilds.json").read_text()), {"backup": {"Env": ["synthetic"]}})
            self.assertEqual(list(path.glob(".pending-*")), [])


class FrontendBehaviorTests(unittest.TestCase):
    def run_node(self, script):
        result = subprocess.run(["node", "-e", script, str(ROOT / "buildroot-external/package/haos-rock5b-manager/assets/app.js")], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_repair_panel_keeps_supervisor_recovery_when_services_failed(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const S = {authenticated: true, csrf: 'csrf', demo: false, stateError: '', repair: {result: null, error: '', at: 0}};
let supervisor = {id: 'supervisor', status: 'failed', disabled: false, actions: ['restart'], reason: 'systemd unit failed'};
let core = {id: 'core', status: 'unavailable', disabled: false, actions: [], reason: 'HA CLI unavailable'};
const calls = [];
const button = (label, handler, cls, disabled) => ({tag: 'button', label, handler, cls, disabled: !!disabled});
const node = (tag, cls, value) => ({tag, cls, value, children: [], append(...items) { this.children.push(...items); return this; }, replaceChildren(...items) { this.children = [...items]; return this; }});
const panel = (title) => ({tag: 'section', title, children: [], append(...items) { this.children.push(...items); return this; }});
const kv = (rows) => ({tag: 'kv', rows});
const note = (value, kind) => ({tag: 'note', text: value, kind});
const empty = (value) => ({tag: 'empty', text: value});
const table = (headers, rows) => ({tag: 'table', headers, rows});
const append = (target, ...items) => { target.append(...items); return target; };
const context = {
  S, button, node, panel, kv, note, empty, table, append,
  list: (value) => Array.isArray(value) ? value : [],
  obj: (value) => value && typeof value === 'object' ? value : {},
  text: (value, fallback = '') => (value === null || value === undefined || value === '' ? fallback : String(value)),
  time: () => 'now',
  capabilities: (item) => Array.isArray(item?.actions) ? item.actions : [],
  serviceMatch: (id) => id === 'supervisor' ? supervisor : id === 'core' ? core : null,
  serviceStatus: (service) => service ? service.status : 'unknown',
  action: async (operation, params) => { calls.push({operation, params}); S.repair.result = {ok: true, issues: [], suggestions: []}; return S.repair.result; },
  runAt: async (output, operation, params, title) => { calls.push({operation, params, title}); return {ok: true}; },
  confirmAction: async () => true,
  fetchState: async () => { calls.push({refresh: true}); }
};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  function repairPanel()'), source.indexOf('  function renderOverview(')), context);
vm.runInContext(source.slice(source.indexOf('  function haAllowed('), source.indexOf('  function renderContainers(')), context);
(async () => {
  const p = context.repairPanel();
  const toolbar = p.children.find((item) => item.tag === 'div' && item.cls === 'toolbar');
  const buttons = toolbar.children;
  assert.deepEqual(buttons.slice(0, 4).map((item) => item.label), ['修复 / 重启 Supervisor', '修复 Supervisor 仓库 / 容器', '检查 Core 配置', '启动 Core']);
  assert.deepEqual(buttons.slice(4).map((item) => item.label), ['重启 Core', 'Supervisor 健康检查', '读取官方修复建议', '刷新状态']);
  assert.equal(buttons[0].disabled, false);
  assert.equal(buttons[3].disabled, true);
  assert.equal(buttons[4].disabled, true);
  const warning = p.children.find((item) => item.tag === 'note' && item.kind === 'warning');
  assert.match(warning.text, /Supervisor 当前为 failed/);
  await buttons[0].handler();
  assert.equal(calls[0].params.target, 'supervisor');
  assert.equal(calls[0].params.action, 'restart');
  assert.equal(calls[0].operation, 'ha.action');

  supervisor = {id: 'supervisor', status: 'active', disabled: false, actions: ['info', 'restart', 'repair', 'update'], reason: 'systemd unit'};
  core = {id: 'core', status: 'stopped', disabled: false, actions: ['info', 'check', 'start', 'stop', 'restart', 'update', 'options'], reason: 'HA CLI'};
  const ready = context.repairPanel();
  const readyButtons = ready.children.find((item) => item.tag === 'div' && item.cls === 'toolbar').children;
  assert.equal(readyButtons[1].disabled, false);
  assert.equal(readyButtons[2].disabled, false);
  assert.equal(readyButtons[3].disabled, false);
  assert.equal(readyButtons[4].disabled, false);
  assert.ok(!ready.children.some((item) => item.tag === 'note' && item.kind === 'warning'));

  S.authenticated = false;
  const locked = context.repairPanel();
  assert.equal(locked.children.find((item) => item.tag === 'div' && item.cls === 'toolbar').children[0].disabled, true);
})().catch((error) => { console.error(error); process.exit(1); });
""")

    def test_config_editor_uses_descriptor_not_demo_gate(self):
        self.run_node(r"""
const fs = require('node:fs');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const slice = source.slice(source.indexOf('  function configEditor('), source.indexOf('  function renderSystem('));
assert.ok(!/S\.demo/.test(slice));
assert.ok(slice.includes('d.supported !== true || d.editable !== true || d.readonly === true'));
assert.ok(slice.includes('preview.ok !== true || preview.supported !== true || preview.readonly !== false'));
assert.ok(slice.includes('d.supported === true && d.editable === true && d.readonly === false'));
const repair = source.slice(source.indexOf('  function repairPanel()'), source.indexOf('  function renderOverview('));
assert.ok(!/innerHTML|eval\(|document\.write/.test(repair));
""")

    def test_expire_session_clears_state_and_discards_stale_snapshot(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const elements = {};
const $ = (id) => elements[id] || (elements[id] = {hidden: false, textContent: '', open: false, replaceChildren() {}, close() { this.open = false; }});
const S = {
  authenticated: true, demo: false, csrf: 'csrf', state: {old: true}, sessionGeneration: 0,
  metrics: {old: true}, stateError: '', metricError: '', stateAt: 123, stateBusy: false, metricsBusy: false,
  tasks: [], taskSeq: 0, taskReads: 0, rollbackTokens: new Map(), rebuildTargets: new Map(), selectedContainer: '',
  ota: {result: {}, at: 1, busy: false, reason: ''}, slots: {result: {}, at: 1, busy: false, error: ''}, ssh: {needsRefresh: false},
  network: {result: {}, at: 1, busy: false, error: ''}, repair: {result: {}, at: 1, busy: false, error: ''}, official: {},
  logs: {source: 'host', lines: 200, filter: '', paused: false, follow: true, busy: false, text: 'old', at: 1, truncated: true},
  terminal: {unavailable: ''}
};
let resolveState;
let settled = null;
const context = {
  S, $, console, disposeSSH: null, confirmResolve: null,
  api: () => new Promise((resolve) => { resolveState = resolve; }),
  updateBackendTasks() {}, renderPage() {}, updateGlobal() {}, destroyTerminalUI() {}, loginControls() {}, finishConfirm() {},
  settleTask(task, result) { const resolve = task.resolve; task.resolve = null; if (resolve) resolve(result); settled = result; },
  resetTerminalResources() {}
};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  function expireSession()'), source.indexOf('  function taskOutcome(')), context);
S.tasks = [{id: 1, status: 'running', resolve(result) { settled = result; }}];
const pending = context.fetchState(false);
context.expireSession();
assert.equal(S.authenticated, false);
assert.equal(S.state, null);
assert.equal(S.metrics, null);
assert.equal(S.logs.text, '');
assert.equal(S.slots.result, null);
assert.equal(S.slots.at, null);
assert.equal(S.tasks.length, 0);
assert.equal(S.stateBusy, false);
assert.equal(S.taskReads, 0);
assert.equal(S.rollbackTokens.size, 0);
assert.ok(S.sessionGeneration >= 1);
assert.equal(settled.status, 'unknown');
resolveState({stale: true});
pending.then(() => {
  assert.equal(S.state, null, 'stale response must not repopulate state');
  assert.equal(S.authenticated, false);
  assert.equal(S.stateBusy, false);
}).catch((error) => { console.error(error); process.exitCode = 1; });
""")

    def test_addon_enter_container_only_for_running_matching_container(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const S = {state: {containers: [
  {id: 'a'.repeat(64), name: 'addon_core_ssh', status: 'running', category: 'managed'},
  {id: 'b'.repeat(64), name: 'app_core_configurator', status: 'exited', category: 'managed'},
  {id: 'c'.repeat(64), name: 'app_core_other', status: 'running', category: 'managed'},
  {id: 'd'.repeat(64), name: 'addon_core_unknown', status: 'running', category: 'unknown'}
]}, terminal: {target: ''}};
let hash = '';
const location = {set hash(value) { hash = value; }};
let docker = true;
const list = (value) => Array.isArray(value) ? value.slice(0, 512) : [];
const table = (headers, rows) => ({headers, rows});
const button = (label, handler, cls) => ({label, handler, cls, tag: 'button'});
const node = (tag, cls, value) => ({tag, cls, value, textContent: value});
const statusBadge = (value) => ({tag: 'span', value});
const empty = (value) => ({tag: 'div', value});
const addonTable = {replaceChildren(child) { this.child = child; }};
const addonRows = [
  {name: 'SSH', slug: 'core_ssh', version: '1', state: 'started', update_available: false},
  {name: 'Editor', slug: 'core_configurator', version: '2', state: 'stopped', update_available: false},
  {name: 'Other', slug: 'core_other', version: '3', state: 'started', update_available: false},
  {name: 'Unknown', slug: 'core_unknown', version: '4', state: 'started', update_available: false}
];
const context = {S, location, list, dockerAvailable: () => docker, table, button, node, statusBadge, empty, addonTable, addonRows, console};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('    function addonTerminalContainer('), source.indexOf('    function requestAddonParams(')), context);
context.drawAddons();
const rows = context.addonTable.child.rows;
assert.equal(rows[0][5].label, '进入容器');
assert.equal(rows[1][5].tag, 'span');
assert.equal(rows[2][5].label, '进入容器');
assert.equal(rows[3][5].tag, 'span');
rows[0][5].handler();
assert.equal(S.terminal.target, 'a'.repeat(64));
assert.equal(hash, '#terminal');
docker = false;
context.drawAddons();
assert.equal(context.addonTable.child.rows[0][5].tag, 'span');
""")

    def test_terminal_resources_demo_and_failed_load_can_retry(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const S = {demo: true, terminal: {unavailable: ''}};
const window = {};
let loads = 0;
const node = (tag) => ({
  tag, listeners: {},
  addEventListener(type, fn) { this.listeners[type] = fn; },
  set src(value) { this._src = value; }, set href(value) { this._href = value; }
});
const document = {head: {append(element) {
  loads++;
  setTimeout(() => {
    if (typeof window.Terminal === 'function' && typeof window.FitAddon?.FitAddon === 'function') element.listeners.load?.();
    else element.listeners.error?.();
  }, 0);
}}};
const context = {S, window, document, node, setTimeout, clearTimeout, Promise, console};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  let terminalResources = null;'), source.indexOf('  function renderTerminal(')), context);
(async () => {
  assert.equal(await context.loadTerminalResources(), false);
  assert.equal(loads, 0);
  assert.match(S.terminal.unavailable, /隔离演示/);
  S.demo = false;
  assert.equal(await context.loadTerminalResources(), false);
  assert.equal(loads, 1);
  assert.match(S.terminal.unavailable, /可重试/);
  window.Terminal = function Terminal() {};
  window.FitAddon = {FitAddon: function FitAddon() {}};
  assert.equal(await context.loadTerminalResources(), true);
  assert.equal(loads, 2);
  assert.equal(S.terminal.unavailable, '');
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")

    def test_logout_without_csrf_still_expires_local_session(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const elements = {};
const $ = (id) => elements[id] || (elements[id] = {hidden: false, disabled: false, textContent: '', addEventListener(type, fn) { this.listener = fn; }});
let expired = false;
const context = {$, console, api: async () => { throw new Error('未提供 CSRF 授权，写请求已禁用。'); }, expireSession() { expired = true; }};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf("  $('logout').addEventListener"), source.indexOf("  $('refresh').addEventListener")), context);
(async () => {
  await elements.logout.listener();
  assert.equal(expired, true);
  assert.equal(elements.logout.disabled, false);
  assert.equal(elements['connection-banner'].hidden, false);
  assert.match(elements['connection-banner'].textContent, /不能声称服务端会话已撤销/);
  assert.match(elements['gate-status'].textContent, /本地会话已清理/);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")

    def test_mobile_sidebar_inert_aria_focus_and_escape(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
let focused = null;
const make = (id) => {
  const classes = new Set(); const attrs = {}; const listeners = {};
  return {
    id, attrs, listeners,
    classList: {toggle(name, on) { if (on) classes.add(name); else classes.delete(name); }, contains(name) { return classes.has(name); }},
    setAttribute(key, value) { attrs[key] = String(value); },
    removeAttribute(key) { delete attrs[key]; },
    addEventListener(type, fn) { listeners[type] = fn; },
    focus() { focused = this; },
    querySelector() { return pageLink; }
  };
};
const sidebar = make('sidebar'); const toggle = make('nav-toggle'); const nav = make('navigation'); const close = make('nav-close'); const body = make('body');
const pageLink = make('current-page');
const elements = {sidebar, 'nav-toggle': toggle, navigation: nav, 'nav-close': close};
const media = {matches: true, addEventListener() {}};
const window = {matchMedia: () => media, addEventListener() {}};
let keydown = null;
const document = {body, addEventListener(type, fn) { if (type === 'keydown') keydown = fn; }};
const context = {window, document, $: (id) => elements[id], console};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  const mobileNav ='), source.indexOf('  function text(')), context);
vm.runInContext(source.slice(source.indexOf("  $('nav-toggle').addEventListener"), source.indexOf('  window.addEventListener(\'hashchange\'')), context);
assert.equal(sidebar.attrs.inert, '');
assert.equal(sidebar.attrs['aria-hidden'], 'true');
assert.equal(toggle.attrs['aria-expanded'], 'false');
toggle.listeners.click();
assert.equal(sidebar.classList.contains('open'), true);
assert.equal(body.classList.contains('nav-open'), true);
assert.equal(sidebar.attrs.inert, undefined);
assert.equal(sidebar.attrs['aria-hidden'], 'false');
assert.equal(toggle.attrs['aria-expanded'], 'true');
assert.equal(focused, pageLink);
let prevented = false;
keydown({key: 'Escape', preventDefault() { prevented = true; }});
assert.equal(prevented, true);
assert.equal(sidebar.classList.contains('open'), false);
assert.equal(body.classList.contains('nav-open'), false);
assert.equal(sidebar.attrs.inert, '');
assert.equal(toggle.attrs['aria-expanded'], 'false');
assert.equal(focused, toggle);
close.listeners.click();
assert.equal(focused, toggle);
media.matches = false;
context.setSidebarOpen(false);
assert.equal(sidebar.attrs.inert, undefined);
assert.equal(sidebar.attrs['aria-hidden'], undefined);
assert.equal(toggle.attrs['aria-expanded'], 'false');
""")

    def test_pip_panel_status_preview_apply_and_rollback_flow(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const target = 'https://pypi.tuna.tsinghua.edu.cn/simple';
const S = {authenticated: true, csrf: 'csrf', demo: false, stateError: ''};
const calls = [];
let statusCalls = 0;
const initial = {ok: true, available: true, writable: true, current: null, current_configured: false,
  current_hidden: false, desired: null, managed: false, in_sync: false, preset: target,
  rollback_available: false, last_applied: null, previous: null, previous_hidden: false,
  reason: '写入 Core 容器内 /etc/pip.conf'};
const afterApply = {...initial, current: target, current_configured: true, desired: target,
  managed: true, in_sync: true, rollback_available: true, last_applied: target};
const afterRollback = {...initial, rollback_available: false};
const node = (tag, cls, value) => ({tag, cls, value, textContent: value, children: [], hidden: false,
  append(...items) { this.children.push(...items); return this; },
  replaceChildren(...items) { this.children = [...items]; return this; },
  addEventListener(type, handler) { this.listener = handler; }, setAttribute() {}});
const button = (label, handler, cls, disabled) => ({tag: 'button', label, handler, cls, disabled: !!disabled});
const panel = (title) => ({tag: 'section', title, children: [], append(...items) { this.children.push(...items); return this; }});
const input = (type, value, max) => Object.assign(node('input'), {type, value, maxLength: max});
const field = (label, control) => ({tag: 'div', label, control});
const kv = (rows) => ({tag: 'kv', rows});
const note = (value, kind) => ({tag: 'note', text: value, kind});
const append = (parent, ...items) => { parent.append(...items); return parent; };
const context = {
  S, node, button, panel, input, field, kv, note, append,
  text: (value, fallback = '') => (value === null || value === undefined || value === '' ? fallback : String(value)),
  validToken: (value) => typeof value === 'string' && /^[A-Za-z0-9_-]{1,100}$/.test(value),
  resultBlock: (result) => ({tag: 'result', result}),
  action: async (operation) => { calls.push({operation}); statusCalls += 1;
    return statusCalls === 1 ? initial : statusCalls === 2 ? afterApply : afterRollback; },
  runAt: async (destination, operation, params, title) => { calls.push({operation, params, title});
    if (operation === 'pip.preview') return {ok: true, token: 'preview-token-123', ttl: 300};
    if (operation === 'pip.apply') return {ok: true};
    if (operation === 'pip.rollback') return {ok: true};
    return null; }
};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  function pipPanel()'), source.indexOf('  function timeNetPanel()')), context);
(async () => {
  const p = context.pipPanel();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(statusCalls, 1);
  const toolbar = p.children.find((item) => item.tag === 'div' && item.cls === 'toolbar');
  const editorWrap = p.children[p.children.length - 1];
  const [urlField, actions] = editorWrap.children;
  const [preset, apply, rollback] = actions.children;
  const url = urlField.control;
  assert.equal(url.value, target);
  assert.equal(apply.disabled, false);
  assert.equal(rollback.disabled, true);
  url.value = 'http://insecure.invalid/simple';
  url.listener();
  assert.equal(apply.disabled, true);
  preset.handler();
  assert.equal(url.value, target);
  assert.equal(apply.disabled, false);
  await apply.handler();
  assert.deepEqual(calls.filter((item) => ['pip.preview', 'pip.apply', 'pip.rollback'].includes(item.operation)).map((item) => item.operation),
    ['pip.preview', 'pip.apply']);
  const applied = calls.find((item) => item.operation === 'pip.apply');
  assert.equal(applied.params.token, 'preview-token-123');
  assert.equal(applied.params.confirm, true);
  assert.equal(statusCalls, 2);
  assert.equal(rollback.disabled, false);
  await rollback.handler();
  const rolled = calls.find((item) => item.operation === 'pip.rollback');
  assert.equal(rolled.params.confirm, true);
  assert.equal(statusCalls, 3);
  assert.equal(rollback.disabled, true);
})().catch((error) => { console.error(error); process.exit(1); });
""")

    def test_companion_operations_registered_in_frontend_contracts(self):
        from haos_manager.broker import OPERATIONS as BROKER_OPERATIONS
        app = (ROOT / "buildroot-external/package/haos-rock5b-manager/assets/app.js").read_text(encoding="utf-8")

        def frontend_set(name):
            match = re.search(rf"const {name} = new Set\(\[(.*?)\]\)", app, re.S)
            self.assertIsNotNone(match, name)
            return set(re.findall(r"'([a-z][a-z._]*)'", match.group(1)))

        operations, asynchronous = frontend_set("OPERATIONS"), frontend_set("ASYNC_OPERATIONS")
        mutations = {"images.clean", "journal.clean", "mirrors.apply", "pip.apply", "pip.rollback", "auth.reset",
                     "core.safe_restart", "store.add", "store.remove", "recorder.apply", "time.sync", "supervisor.recover"}
        reads = {"images.list", "images.preview", "journal.status", "journal.preview", "mirrors.status",
                 "mirrors.preview", "pip.status", "pip.preview", "auth.list", "store.list", "recorder.status",
                 "recorder.preview", "netcheck.run"}
        companion = mutations | reads
        self.assertTrue(companion <= BROKER_OPERATIONS)
        self.assertTrue(companion <= operations)
        self.assertTrue(mutations <= Operations.MUTATIONS)
        self.assertTrue(mutations <= asynchronous)
        self.assertFalse(reads & asynchronous)
        for marker in ("function imagesCleanupPanel()", "function journalPanel()", "function mirrorsPanel()",
                       "function pipPanel()", "function timeNetPanel()", "function storePanel()", "function authPanel()",
                       "function recorderPanel()", "imagesCleanupPanel(), journalPanel()",
                       "mirrorsPanel(), pipPanel(), timeNetPanel()", "storePanel(), authPanel(), recorderPanel()",
                       "'core.safe_restart'", "'supervisor.recover'"):
            self.assertIn(marker, app)
        self.assertNotIn("切换门禁", app)

    def test_maintenance_operations_registered_in_frontend_contracts(self):
        from haos_manager.broker import OPERATIONS as BROKER_OPERATIONS, SYNC_OPERATIONS as BROKER_SYNC
        app = (ROOT / "buildroot-external/package/haos-rock5b-manager/assets/app.js").read_text(encoding="utf-8")

        def frontend_set(name):
            match = re.search(rf"const {name} = new Set\(\[(.*?)\]\)", app, re.S)
            self.assertIsNotNone(match, name)
            return set(re.findall(r"'([a-z][a-z._]*)'", match.group(1)))

        operations, asynchronous = frontend_set("OPERATIONS"), frontend_set("ASYNC_OPERATIONS")
        mutations = {"disk.prune", "recorder.maintain", "core.upgrade", "supervisor.channel"}
        reads = {"disk.scan", "supervisor.channels", "health.history", "repair.history", "jobs.status"}
        self.assertTrue((mutations | reads) <= BROKER_OPERATIONS)
        self.assertTrue((mutations | reads) <= operations)
        self.assertTrue(mutations <= Operations.MUTATIONS)
        self.assertTrue(mutations <= asynchronous)
        self.assertFalse(reads & asynchronous)
        self.assertTrue(reads <= BROKER_SYNC)
        self.assertFalse(mutations & BROKER_SYNC)
        for marker in ("function dockerPrunePanel()", "imagesCleanupPanel(), journalPanel(), dockerPrunePanel()",
                       "function coreUpgradePanel()", "function supervisorChannelPanel()",
                       "recorderPanel(), coreUpgradePanel(), supervisorChannelPanel()",
                       "function jobsPanel()", "function healthHistoryPanel()", "function repairHistoryPanel()",
                       "slotsPanel(), hostPowerPanel(), jobsPanel(), healthHistoryPanel(), repairHistoryPanel()",
                       "recorder.maintain", "当前没有 Supervisor 后台任务", "readback_ok", "mismatches",
                       "openPickerKey", "details.dataset.pickerKey", "趋势已暂停，恢复后可切换", "部分来源读取失败",
                       "ipv6_method", "ipv6_address", "ipv6_prefix_length", "ipv6_gateway", "ipv6_dns",
                       "backup_state", "操作前自动备份", "freed_bytes", "usage_after"):
            self.assertIn(marker, app)
        # The UI never offers the test-only backup bypass and never claims a timeout outcome.
        self.assertNotIn("skip_backup", app)
        self.assertIn("'disk.scan', 'supervisor.channels'", app)
        self.assertIn("'disk.prune', 'recorder.maintain', 'core.upgrade', 'supervisor.channel'", app)

    def test_backup_line_and_ipv6_params_follow_backend_contract(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const secret = /password|passwd|secret|token|ticket|private.?key|authorization|cookie|environ|confirmation.?code|^code$|^env$|^csrf$/i;
const node = (tag, cls = '', value) => ({ tag, cls, text: value === undefined ? '' : String(value) });
const context = {
  obj: (v) => v && typeof v === 'object' && !Array.isArray(v) ? v : {}, list: (v) => Array.isArray(v) ? v : [],
  node, append: (parent, ...children) => { parent.children = children; return parent; }, note: (message, kind) => ({ tag: 'note', text: message, kind }),
  statusBadge: () => ({ tag: 'span' }), outcome: () => 'completed', text: (v, f = 'N/A') => (v === null || v === undefined || v === '') ? f : String(v),
  safeJSON: (v, limit = 32768) => { const seen = new WeakSet(); return JSON.stringify(v, function (key, val) {
    if (secret.test(key)) return '[已遮蔽]'; if (val && typeof val === 'object') { if (seen.has(val)) return '[重复对象]'; seen.add(val); } return val; }, 2) || '{}'; }
};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  const BACKUP_STATES'), source.indexOf('  function outcome(')), context);
const line = (result) => { const found = context.resultBlock(result).children.find((item) => item && item.tag === 'note'); return found ? found.text : null; };
const first = line({ ok: true, backup_slug: 'pre-slug', backup_name: 'pre-core.upgrade-20261225-120000', backup_state: 'complete' });
assert.match(first, /操作前自动备份：pre-core\.upgrade-20261225-120000（已创建）/);
assert.match(first, /pre-slug/);
assert.match(line({ ok: false, backup_name: 'x', backup_state: 'failed' }), /（失败）.*未执行变更/);
assert.equal(line({ status: 'unknown', action: 'reindex' }), null, 'a result without backup fields renders no backup line');
assert.match(line({ backup_name: 'n', backup_state: 'weird' }), /操作前自动备份：n（weird）/);
const blocked = context.resultBlock({ ok: false, backup_slug: null, backup_name: 'n', backup_state: 'failed', reason: 'r' });
assert.equal(blocked.children.some((item) => item && item.tag === 'note' && /（失败）/.test(item.text)), true);
assert.ok(!blocked.children.some((item) => item && /skip_backup|skipped/.test(String(item.text))));
""")
        app = (ROOT / "buildroot-external/package/haos-rock5b-manager/assets/app.js").read_text(encoding="utf-8")
        params = app[app.index("    const ipv6Params = () => {"):app.index("    const ipv6Label =")]
        for marker in ("ipv6_method: ipv6Method.value", "data.ipv6_address = addr", "data.ipv6_prefix_length = Number(ipv6Prefix.value)",
                       "Number(ipv6Prefix.value) < 1 || Number(ipv6Prefix.value) > 128", "servers.length > 2"):
            self.assertIn(marker, params)
        self.assertIn("if (!ipv6Method.value) return {};", params)
        self.assertIn("if (ipv6Method.value === 'manual') {", params)


class HardwareDisplayTests(unittest.TestCase):
    def test_gpu_npu_display_contract(self):
        script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const S = {authenticated: true, metricError: '', metricsBusy: false, hardwareTab: 'GPU'};
const context = {S, MAX_TEXT: 262144, METRIC_TTL: 6000,
  document: {hidden: false}, updateGlobal() {}, updateMetricNodes() {}};
vm.createContext(context);
vm.runInContext(source.match(/  const TEMPERATURE = .*;/)[0], context);
for (const [start, end] of [['  function text(', '  function statusBadge('],
  ['  function fresh()', '  function serviceMatch('],
  ['  function pointsForMetric(', '  function trendMetrics('],
  ['  function hardwareMatches(', '  function renderHardwareReadings(']]) {
  vm.runInContext(source.slice(source.indexOf(start), source.indexOf(end)), context);
}
const now = Date.now() / 1000;
const metric = (id, value, unit, status = 'ok', reason = '') =>
  ({id, device: id, value, unit, status, reason, source: 'fixture'});
const gpu = metric('gpu.fb000000.gpu.frequency', 600000000, 'Hz');
const missing = metric('gpu.fb000000.gpu.load', null, '%', 'unavailable', 'source_missing');
const npu = [0, 12, 100].map((value, id) => metric(`npu.core${id}`, value, '%'));
const temperatures = [46.3, 48.5, 50.1, 52].map((value, id) => metric(`thermal.thermal_zone${id}`, value, '°C'));
const info = {thermal_types: {thermal_zone0: 'bigcore0-thermal', thermal_zone1: 'gpu-thermal',
  thermal_zone2: 'npu-thermal', thermal_zone3: 'soc-thermal'}};
S.metrics = {version: 1, sample_time: now, metrics: [gpu, missing, ...npu, ...temperatures], info, history: []};
assert.equal(context.fresh(), true);
assert.equal(context.metricReason(gpu), '');
assert.equal(context.metricReason(missing), 'source_missing');
assert.equal(context.metricReading(gpu).value, 600);
assert.equal(context.metricReading(gpu).unit, 'MHz');
assert.equal(context.metricReading(metric('npu.frequency', 800000, 'kHz')).value, 800);
assert.equal(context.findMetric(vm.runInContext('TEMPERATURE', context), {kind: 'gpu'}).value, 48.5);
assert.equal(context.metricKind(temperatures[0]), 'cpu');
assert.equal(context.metricKind(temperatures[3]), '');
assert.equal(context.deviceKind('notcpu-thermal'), '');
assert.equal(context.deviceKind('notnpu-thermal'), '');
assert.equal(context.deviceKind('bigcore1-thermal'), 'cpu');
assert.equal(context.hardwareMatches(temperatures[1]), true);
assert.equal(context.hardwareMatches(temperatures[2]), false);
assert.equal(context.npuSummary().value, 100);
assert.equal(context.npuSummary().core, '2');
assert.match(context.npuSummary().reason, /三核有效/);
S.metrics.metrics = S.metrics.metrics.filter(m => m.id !== 'npu.core1');
assert.equal(context.npuSummary().value, 100);
assert.match(context.npuSummary().reason, /数据不完整/);
assert.equal(context.metricReason(npu[0]), '');
assert.equal(context.metricReading(npu[0]).value, 0);
const compact = m => ({id: m.id, value: m.value, unit: m.unit, status: m.status});
S.metrics.history = [{sample_time: now - 4, metrics: [compact(gpu)]},
  {sample_time: now - 2, metrics: []}, {sample_time: now, metrics: [compact(gpu)]}];
const points = context.pointsForMetric(gpu);
assert.equal(points.length, 3);
assert.equal(points[0].value, 600);
assert.equal(points[0].unit, 'MHz');
assert.equal(points[1].value, null);
assert.equal(context.metricPattern('npu.a+[b]').test('npu.a+[b]'), true);
assert.equal(context.metricPattern('npu.a+[b]').test('npu.aaab'), false);
S.metrics = {...S.metrics, metrics: [], status: 'unavailable', reason: '采集服务不可达'};
assert.equal(context.fresh(), false);
assert.equal(context.metricReason(null), '采集服务不可达');
assert.equal(context.npuSummary().value, null);
assert.equal(context.pointsForMetric(gpu).length, 3);
S.metrics = {version: 1, sample_time: now - 20, metrics: [gpu], history: []};
assert.equal(context.fresh(), false);
assert.match(context.metricReason(gpu), /过期/);
context.updateMetricNodes = () => {};
vm.runInContext(source.slice(source.indexOf('  async function fetchMetrics()'),
  source.indexOf('  function fresh()')), context);
context.api = async () => ({version: 1, sample_time: now,
  metrics: [...Array.from({length: 600}, (_, id) => metric(`cpu.${id}`, 1, '%')), gpu], history: []});
context.fetchMetrics().then(() => {
  assert.equal(S.metrics.metrics.length, 601);
  assert.equal(context.findMetric(/^gpu\..*\.frequency$/).value, 600000000);
}).catch(error => {console.error(error); process.exitCode = 1;});
"""
        result = subprocess.run(["node", "-e", script, str(ROOT / "buildroot-external/package/haos-rock5b-manager/assets/app.js")], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


class CompanionCapabilityTests(unittest.IsolatedAsyncioTestCase):
    """A 清单能力：镜像清理、换源、HA 密码、安全模式、仓库、recorder、时间/网络、Supervisor 修复。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="manager-companion-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.ops = Operations(self.base / "never-created", fixture=True)
        self.engine = self.ops.containers.engine
        self.now = 100.0
        self.ops.containers.clock = lambda: self.now

    async def call(self, operation, **params):
        return await self.ops.dispatch(operation, params)

    async def test_images_list_protects_managed_approved_and_in_use(self):
        result = await self.call("images.list")
        self.assertTrue(result["ok"], result)
        rows = {row["id"]: row for row in result["images"]}
        dangling = rows["sha256:" + "3" * 64]
        self.assertFalse(dangling["protected"])
        self.assertEqual(dangling["tags"], [])
        self.assertTrue(rows["sha256:" + "1" * 64]["protected"])
        self.assertTrue(rows["sha256:" + "2" * 64]["protected"])
        self.assertEqual(result["reclaimable_bytes"], 8192)
        self.assertEqual(result["layers_bytes"], 16384 + 16384 + 8192)

    async def test_images_preview_clean_readback_and_token_replay(self):
        identity = "sha256:" + "3" * 64
        preview = await self.call("images.preview", ids=[identity])
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["estimated_bytes"], 8192)
        cleaned = await self.call("images.clean", token=preview["token"])
        self.assertTrue(cleaned["ok"], cleaned)
        self.assertEqual(cleaned["removed"], [identity])
        self.assertEqual(cleaned["freed_bytes"], 8192)
        replay = await self.call("images.clean", token=preview["token"])
        self.assertFalse(replay["ok"])
        listing = await self.call("images.list")
        self.assertNotIn(identity, {row["id"] for row in listing["images"]})

    async def test_images_preview_rejects_protected_unknown_and_invalid(self):
        protected = await self.call("images.preview", ids=["sha256:" + "1" * 64])
        self.assertFalse(protected["ok"])
        unknown = await self.call("images.preview", ids=["sha256:" + "9" * 64])
        self.assertFalse(unknown["ok"])
        invalid = await self.call("images.preview", ids=["not-an-image"])
        self.assertFalse(invalid["ok"])
        empty = await self.call("images.preview", ids=[])
        self.assertFalse(empty["ok"])

    async def test_images_clean_stops_when_target_gains_protection(self):
        identity = "sha256:" + "3" * 64
        preview = await self.call("images.preview", ids=[identity])
        self.engine.containers[FIXTURE_ID]["Image"] = identity
        cleaned = await self.call("images.clean", token=preview["token"])
        self.assertFalse(cleaned["ok"])
        self.assertEqual(cleaned["removed"], [])

    async def test_journal_status_preview_clean_and_bounds(self):
        status = await self.call("journal.status")
        self.assertEqual(status["usage_bytes"], 72 * 1024**2)
        preview = await self.call("journal.preview", mode="size", value=64)
        self.assertTrue(preview["ok"], preview)
        cleaned = await self.call("journal.clean", token=preview["token"], confirm=True)
        self.assertTrue(cleaned["ok"], cleaned)
        self.assertGreater(cleaned["freed_bytes"], 0)
        self.assertEqual(cleaned["usage_bytes"], status["usage_bytes"] - cleaned["freed_bytes"])
        for params in ({"mode": "other", "value": 1}, {"mode": "size", "value": 1},
                       {"mode": "time", "value": 0}, {"mode": "time", "value": 91}):
            self.assertFalse((await self.call("journal.preview", **params))["ok"])
        self.assertFalse((await self.call("journal.clean", token=preview["token"], confirm=False))["ok"])

    async def test_mirrors_preview_apply_and_validation(self):
        status = await self.call("mirrors.status")
        self.assertTrue(status["ok"])
        self.assertTrue(status["writable"])
        preview = await self.call("mirrors.preview", mirrors=["https://docker.example.invalid", "https://docker.example.invalid/"])
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["target"], ["https://docker.example.invalid"])
        applied = await self.call("mirrors.apply", token=preview["token"], confirm=True)
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(self.engine.mirrors, ["https://docker.example.invalid"])
        for url in ("http://docker.example.invalid", "https://127.0.0.1", "https://192.168.1.1",
                    "https://user:pass@docker.example.invalid", "https://docker.example.invalid/path"):
            self.assertFalse((await self.call("mirrors.preview", mirrors=[url]))["ok"])
        self.assertFalse((await self.call("mirrors.preview", mirrors=[]))["ok"])

    async def test_core_pip_fixture_flow_reconcile_and_rollback(self):
        target = "https://pypi.tuna.tsinghua.edu.cn/simple"
        alternate = "https://mirrors.aliyun.com/pypi/simple"
        status = await self.call("pip.status")
        self.assertTrue(status["ok"], status)
        self.assertTrue(status["available"])
        self.assertIsNone(status["current"])
        self.assertEqual(status["preset"], target)
        self.assertFalse(status["managed"])
        self.assertFalse(status["rollback_available"])
        for url in ("http://pypi.tuna.tsinghua.edu.cn/simple", "https://user:pass@pypi.tuna.tsinghua.edu.cn/simple",
                    "https://127.0.0.1/simple", "https://192.168.1.2/simple", "https://pypi.org/simple?x=1",
                    "https://pypi.org/simple#frag", "https://pypi.org/simple/../x", "https://localhost/simple",
                    "https://pypi.org/simple\n[global]"):
            self.assertFalse((await self.call("pip.preview", index_url=url))["ok"], url)
        preview = await self.call("pip.preview", index_url=target + "/")
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["target"], target)
        self.assertTrue(preview["changed"])
        self.assertFalse((await self.call("pip.apply", token=preview["token"], confirm=False))["ok"])
        preview = await self.call("pip.preview", index_url=target)
        applied = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["current"], target)
        self.assertEqual(applied["desired"], target)
        self.assertTrue(applied["in_sync"])
        self.assertTrue(applied["rollback_available"])
        self.assertIn("index-url = " + target, self.ops._fixture_pip_conf)
        self.assertIn("disable-pip-version-check = true", self.ops._fixture_pip_conf)
        self.assertIn("prefer-binary = true", self.ops._fixture_pip_conf)
        replay = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertFalse(replay["ok"])

        # Core container recreation loses /etc/pip.conf changes; the reconciler restores the persistent target.
        self.ops._fixture_pip_conf = ("[global]\ndisable-pip-version-check = true\n"
                                      "no-cache-dir = false\nprefer-binary = true\n")
        after_recreate = await self.call("pip.status")
        self.assertFalse(after_recreate["in_sync"])
        reconciled = await self.ops.reconcile_core_pip()
        self.assertTrue(reconciled["ok"], reconciled)
        self.assertTrue(reconciled["changed"])
        self.assertIn("index-url = " + target, self.ops._fixture_pip_conf)
        self.assertFalse((await self.ops.reconcile_core_pip())["changed"])

        preview = await self.call("pip.preview", index_url=alternate)
        applied = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["current"], alternate)
        self.assertEqual(applied["previous"], target)
        rolled = await self.call("pip.rollback", confirm=True)
        self.assertTrue(rolled["ok"], rolled)
        self.assertTrue(rolled["rolled_back"])
        self.assertEqual(rolled["current"], target)
        self.assertEqual(rolled["desired"], target)
        self.assertFalse(rolled["rollback_available"])
        self.assertIn("index-url = " + target, self.ops._fixture_pip_conf)
        self.assertFalse((await self.call("pip.rollback", confirm=True))["ok"])

        preview = await self.call("pip.preview", index_url=None)
        self.assertTrue(preview["ok"], preview)
        self.assertIsNone(preview["target"])
        removed = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertTrue(removed["ok"], removed)
        self.assertIsNone(removed["current"])
        self.assertIsNone(removed["desired"])
        self.assertNotIn("index-url", self.ops._fixture_pip_conf)
        self.assertIn("disable-pip-version-check = true", self.ops._fixture_pip_conf)

        self.ops._pip_save_state(target, None)
        await self.call("demo.scenario", name="docker-offline")
        offline = await self.call("pip.status")
        self.assertTrue(offline["ok"])
        self.assertFalse(offline["available"])
        self.assertFalse((await self.call("pip.preview", index_url=target))["ok"])
        self.assertFalse((await self.ops.reconcile_core_pip())["ok"])

    async def test_auth_list_reset_never_echoes_password(self):
        listing = await self.call("auth.list")
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["users"][0]["username"], "kylin")
        secret = "new-secret-password-123"
        result = await self.call("auth.reset", username="kylin", password=secret, confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertNotIn(secret, json.dumps(result))
        self.assertFalse((await self.call("auth.reset", username="kylin", password="short", confirm=True))["ok"])
        self.assertFalse((await self.call("auth.reset", username="ghost", password=secret, confirm=True))["ok"])
        self.assertFalse((await self.call("auth.reset", username="kylin", password=secret, confirm=False))["ok"])

    async def test_core_safe_restart_requires_confirmation(self):
        self.assertFalse((await self.call("core.safe_restart", confirm=False))["ok"])
        result = await self.call("core.safe_restart", confirm=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["safe_mode"])

    async def test_store_list_add_remove_protects_core_and_local(self):
        listing = await self.call("store.list")
        self.assertTrue(listing["ok"])
        protected = {repo["slug"] for repo in listing["repositories"] if repo["protected"]}
        self.assertEqual(protected, {"core", "local"})
        added = await self.call("store.add", url="https://github.com/example/addons", confirm=True)
        self.assertTrue(added["ok"], added)
        self.assertFalse((await self.call("store.add", url="http://github.com/example/addons", confirm=True))["ok"])
        self.assertFalse((await self.call("store.remove", slug="core", confirm=True))["ok"])
        removed = await self.call("store.remove", slug="a0d7b954", confirm=True)
        self.assertTrue(removed["ok"], removed)

    async def test_recorder_status_preview_apply_writes_config(self):
        status = await self.call("recorder.status")
        self.assertTrue(status["ok"])
        self.assertEqual(status["purge_keep_days"], 10)
        self.assertEqual(status["source"], "default")
        preview = await self.call("recorder.preview", days=30)
        self.assertTrue(preview["ok"], preview)
        applied = await self.call("recorder.apply", token=preview["token"], confirm=True)
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["purge_keep_days"], 30)
        after = await self.call("recorder.status")
        self.assertEqual(after["purge_keep_days"], 30)
        self.assertEqual(after["source"], "configured")
        self.assertIn("recorder:\n  purge_keep_days: 30", self.ops._fixture_recorder)
        self.assertFalse((await self.call("recorder.preview", days=0))["ok"])
        self.assertFalse((await self.call("recorder.preview", days=366))["ok"])

    async def test_time_sync_netcheck_and_supervisor_recover(self):
        self.assertFalse((await self.call("time.sync", confirm=False))["ok"])
        synced = await self.call("time.sync", confirm=True)
        self.assertTrue(synced["ok"])
        self.assertTrue(synced["synchronized"])
        check = await self.call("netcheck.run")
        self.assertTrue(check["ok"])
        for row in check["targets"]:
            self.assertIsInstance(row["resolved"], bool)
            self.assertIsInstance(row["tcp_ok"], bool)
            self.assertIsInstance(row["latency_ms"], int)
        recovered = await self.call("supervisor.recover", confirm=True)
        self.assertTrue(recovered["ok"], recovered)
        self.assertEqual(len(recovered["containers"]), 6)
        self.assertTrue(all(row["running"] for row in recovered["containers"]))

    async def test_orphan_operations_removed_and_docker_offline_gates_images(self):
        for operation in ("settings.preview", "settings.apply", "hardware.apply"):
            result = await self.call(operation)
            self.assertFalse(result["ok"])
            self.assertTrue(result.get("readonly"))
        await self.call("demo.scenario", name="docker-offline")
        gated = await self.call("images.list")
        self.assertFalse(gated["ok"])
        self.assertTrue(gated.get("readonly"))


class CompanionProductionTests(unittest.IsolatedAsyncioTestCase):
    """生产路径：固定 argv、文件事务与回读，全部 mock，不触板。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="manager-companion-prod-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.ops = Operations(self.base / "prod", fixture=False)
        self.root = patch("haos_manager.operations.os.geteuid", lambda: 0)
        self.root.start()
        self.addCleanup(self.root.stop)
        real_fstat, real_stat = os.fstat, os.stat

        def as_root(info):
            values = list(info[:10])
            values[4] = 0
            return os.stat_result(values)

        def root_fstat(fd):
            return as_root(real_fstat(fd))

        def root_stat(path, *args, **kwargs):
            return as_root(real_stat(path, *args, **kwargs))

        for name, replacement in (("fstat", root_fstat), ("stat", root_stat)):
            change = patch(f"haos_manager.operations.os.{name}", replacement)
            change.start()
            self.addCleanup(change.stop)

    async def call(self, operation, **params):
        return await self.ops.dispatch(operation, params)

    def _daemon_files(self, mirrors):
        etc = self.base / "etc"
        etc.mkdir(exist_ok=True)
        overlay = self.base / "overlay-daemon.json"
        overlay.write_text(json.dumps({"log-driver": "journald", "registry-mirrors": mirrors}, indent=4) + "\n")
        daemon = etc / "daemon.json"
        if daemon.exists():
            daemon.unlink()
        os.link(overlay, daemon)
        self.ops.DAEMON_JSON = str(daemon)
        self.ops.DAEMON_OVERLAY = str(overlay)
        return daemon, overlay

    async def test_mirrors_apply_hot_reload_readback_and_rollback(self):
        daemon, overlay = self._daemon_files(["https://old.example.invalid"])
        old_content = overlay.read_bytes()
        calls = []

        async def run(argv, timeout=15):
            calls.append(argv)
            self.assertEqual(argv[:4], ["/usr/bin/systemctl", "kill", "--signal=HUP", "docker.service"])
            return ""

        self.ops.runner.run = run
        self.ops.containers.engine.info = AsyncMock(return_value={
            "RegistryConfig": {"Mirrors": ["https://new.example.invalid/"]}})
        preview = await self.call("mirrors.preview", mirrors=["https://new.example.invalid"])
        self.assertTrue(preview["ok"], preview)
        applied = await self.call("mirrors.apply", token=preview["token"], confirm=True)
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["effective"], ["https://new.example.invalid"])
        self.assertEqual(json.loads(overlay.read_text())["registry-mirrors"], ["https://new.example.invalid"])
        self.assertEqual(json.loads(overlay.read_text())["log-driver"], "journald")

        before_second = overlay.read_bytes()
        self.ops.containers.engine.info = AsyncMock(return_value={
            "RegistryConfig": {"Mirrors": ["https://old.example.invalid/"]}})
        preview = await self.call("mirrors.preview", mirrors=["https://broken.example.invalid"])
        applied = await self.call("mirrors.apply", token=preview["token"], confirm=True)
        self.assertFalse(applied["ok"])
        self.assertTrue(applied["rolled_back"])
        self.assertEqual(overlay.read_bytes(), before_second)

    async def test_mirrors_status_readonly_without_persistent_mount(self):
        etc = self.base / "etc"
        etc.mkdir(exist_ok=True)
        daemon = etc / "daemon.json"
        daemon.write_text(json.dumps({"registry-mirrors": ["https://old.example.invalid"]}))
        self.ops.DAEMON_JSON = str(daemon)
        self.ops.DAEMON_OVERLAY = str(self.base / "absent-overlay.json")
        self.ops.containers.engine.info = AsyncMock(return_value={"RegistryConfig": {"Mirrors": []}})
        status = await self.call("mirrors.status")
        self.assertTrue(status["ok"])
        self.assertFalse(status["writable"])
        preview = await self.call("mirrors.preview", mirrors=["https://new.example.invalid"])
        self.assertFalse(preview["ok"])
        self.assertTrue(preview.get("readonly"))

    async def test_core_pip_apply_persists_readback_rollback_and_reconciles(self):
        state = self.base / "prod"
        state.mkdir(mode=0o700)
        state.chmod(0o700)
        self.ops.store._check = lambda: None
        target = "https://pypi.tuna.tsinghua.edu.cn/simple"
        r0 = hashlib.sha256(b"base-pip-conf").hexdigest()
        r1 = hashlib.sha256(b"tuna-pip-conf").hexdigest()
        container = {"index_url": None, "revision": r0}
        calls = []

        async def pip(identity, arguments):
            self.assertEqual(identity, MANAGED_ID)
            calls.append(list(arguments))
            action = arguments[0]
            if action == "status":
                return {"ok": True, "duplicates": 1 if container["index_url"] else 0, **container}
            if action == "set":
                self.assertEqual(arguments[1], container["revision"])
                self.assertEqual(arguments[2], target)
                container.update(index_url=target, revision=r1)
                return {"ok": True, "duplicates": 1, **container}
            if action == "remove":
                self.assertEqual(arguments[1], container["revision"])
                container.update(index_url=None, revision=r0)
                return {"ok": True, "duplicates": 0, **container}
            raise AssertionError(arguments)

        self.ops._core_container = AsyncMock(return_value=MANAGED_ID)
        self.ops._docker_pip = pip
        status = await self.call("pip.status")
        self.assertTrue(status["ok"], status)
        self.assertTrue(status["available"])
        self.assertIsNone(status["current"])
        preview = await self.call("pip.preview", index_url=target)
        self.assertTrue(preview["ok"], preview)
        self.assertTrue(preview["changed"])
        applied = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["current"], target)
        self.assertEqual(applied["desired"], target)
        self.assertTrue(applied["in_sync"])
        self.assertTrue(applied["rollback_available"])
        self.assertEqual(container["index_url"], target)
        self.assertTrue((state / "core-pip.json").exists())
        self.assertEqual(calls[-1], ["set", r0, target])

        # Simulate Core container recreation: /etc/pip.conf loses the setting; reconciliation restores it.
        container.update(index_url=None, revision=r0)
        reconciled = await self.ops.reconcile_core_pip()
        self.assertTrue(reconciled["ok"], reconciled)
        self.assertTrue(reconciled["changed"])
        self.assertEqual(container["index_url"], target)
        self.assertEqual(calls[-1], ["set", r0, target])
        self.assertFalse((await self.ops.reconcile_core_pip())["changed"])

        rolled = await self.call("pip.rollback", confirm=True)
        self.assertTrue(rolled["ok"], rolled)
        self.assertTrue(rolled["rolled_back"])
        self.assertIsNone(rolled["current"])
        self.assertIsNone(rolled["desired"])
        self.assertFalse(rolled["rollback_available"])
        self.assertIsNone(container["index_url"])
        self.assertEqual(calls[-1], ["remove", r1])

    async def test_core_pip_apply_rejects_stale_preview_and_reports_script_rollback(self):
        state = self.base / "prod"
        state.mkdir(mode=0o700)
        state.chmod(0o700)
        self.ops.store._check = lambda: None
        target = "https://pypi.tuna.tsinghua.edu.cn/simple"
        r0 = hashlib.sha256(b"base-pip-conf").hexdigest()
        r9 = hashlib.sha256(b"changed-pip-conf").hexdigest()
        container = {"index_url": None, "revision": r0}
        calls = []

        async def pip(identity, arguments):
            calls.append(list(arguments))
            if arguments[0] == "status":
                return {"ok": True, "duplicates": 0, **container}
            if arguments[0] == "set":
                return {"ok": False, "reason": "readback", "rolled_back": True}
            raise AssertionError(arguments)

        self.ops._core_container = AsyncMock(return_value=MANAGED_ID)
        self.ops._docker_pip = pip
        preview = await self.call("pip.preview", index_url=target)
        container["revision"] = r9
        stale = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertFalse(stale["ok"])
        self.assertFalse(stale["rolled_back"])
        self.assertIn("已变化", stale["reason"])
        self.assertFalse(any(call[0] == "set" for call in calls))

        preview = await self.call("pip.preview", index_url=target)
        failed = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertFalse(failed["ok"])
        self.assertTrue(failed["rolled_back"])
        self.assertFalse((state / "core-pip.json").exists())

    async def test_core_pip_state_save_failure_restores_container(self):
        state = self.base / "prod"
        state.mkdir(mode=0o700)
        state.chmod(0o700)
        self.ops.store._check = lambda: None
        target = "https://pypi.tuna.tsinghua.edu.cn/simple"
        r0 = hashlib.sha256(b"base-pip-conf").hexdigest()
        r1 = hashlib.sha256(b"tuna-pip-conf").hexdigest()
        container = {"index_url": None, "revision": r0}
        calls = []

        async def pip(identity, arguments):
            calls.append(list(arguments))
            if arguments[0] == "status":
                return {"ok": True, "duplicates": 1 if container["index_url"] else 0, **container}
            if arguments[0] == "set":
                container.update(index_url=arguments[2], revision=r1)
                return {"ok": True, "duplicates": 1, **container}
            if arguments[0] == "remove":
                container.update(index_url=None, revision=r0)
                return {"ok": True, "duplicates": 0, **container}
            raise AssertionError(arguments)

        self.ops._core_container = AsyncMock(return_value=MANAGED_ID)
        self.ops._docker_pip = pip
        preview = await self.call("pip.preview", index_url=target)
        with patch.object(self.ops, "_pip_save_state", side_effect=Rejected("state write failed")):
            failed = await self.call("pip.apply", token=preview["token"], confirm=True)
        self.assertFalse(failed["ok"])
        self.assertTrue(failed["rolled_back"])
        self.assertIsNone(container["index_url"])
        self.assertEqual(calls[-1], ["remove", r1])

    async def test_core_pip_script_preserves_keys_and_detects_revision_change(self):
        directory = self.base / "pip-script"
        directory.mkdir()
        conf = directory / "pip.conf"
        original = ("[global]\ndisable-pip-version-check = true\nno-cache-dir = false\n"
                    "prefer-binary = true\n")
        conf.write_text(original, encoding="utf-8")
        script = Operations.CORE_PIP_SCRIPT.replace('PATH = "/etc/pip.conf"', f'PATH = "{conf}"')
        script = script.replace('dir="/etc"', f'dir="{directory}"')
        self.assertNotIn("shell", script.lower())
        self.assertNotIn("subprocess", script)

        def run(*arguments):
            proc = subprocess.run([sys.executable, "-c", script, *arguments],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        target = "https://pypi.tuna.tsinghua.edu.cn/simple"
        status = run("status")
        self.assertIsNone(status["index_url"])
        applied = run("set", status["revision"], target)
        self.assertTrue(applied["ok"], applied)
        content = conf.read_text(encoding="utf-8")
        self.assertIn("index-url = " + target, content)
        self.assertIn("disable-pip-version-check = true", content)
        self.assertIn("prefer-binary = true", content)
        stale = run("set", status["revision"], "https://pypi.org/simple")
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["reason"], "changed")
        current = run("status")
        removed = run("remove", current["revision"])
        self.assertTrue(removed["ok"], removed)
        self.assertEqual(conf.read_text(encoding="utf-8"), original)

    async def test_auth_reset_production_argv_and_readback(self):
        secret = "prod-secret-password-456"
        calls = []

        async def run(argv, timeout=15):
            calls.append(argv)
            if argv[:3] == ["/usr/bin/ha", "auth", "list"]:
                return json.dumps({"result": "ok", "data": {"users": [
                    {"username": "kylin", "name": "Kylin", "is_owner": True, "is_active": True, "local_only": True}]}})
            if argv[:3] == ["/usr/bin/ha", "auth", "reset"]:
                self.assertIn("--password", argv)
                self.assertEqual(argv[argv.index("--password") + 1], secret)
                return json.dumps({"result": "ok", "data": {}})
            raise Rejected("unexpected binary")

        self.ops.runner.run = run
        result = await self.call("auth.reset", username="kylin", password=secret, confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(calls[0][:3], ["/usr/bin/ha", "auth", "list"])
        self.assertEqual(calls[1][:3], ["/usr/bin/ha", "auth", "reset"])
        self.assertEqual(calls[-1][:3], ["/usr/bin/ha", "auth", "list"])

    async def test_store_add_readback_diff_and_remove_in_use_rejection(self):
        before = {"repositories": [{"name": "Official apps", "slug": "core", "protected": True}]}
        after = {"repositories": [{"name": "Official apps", "slug": "core", "protected": True},
                                  {"name": "Example", "slug": "abcd1234", "protected": False}]}
        self.ops._store_list = AsyncMock(side_effect=[before, after])
        self.ops._cli_data = AsyncMock(return_value={})
        added = await self.call("store.add", url="https://github.com/example/addons", confirm=True)
        self.assertTrue(added["ok"], added)
        self.assertEqual(added["added"], ["abcd1234"])
        self.ops._store_list = AsyncMock(return_value=after)
        self.ops._cli_data = AsyncMock(side_effect=Rejected("HA CLI rejected operation"))
        removed = await self.call("store.remove", slug="abcd1234", confirm=True)
        self.assertFalse(removed["ok"])
        self.assertIn("仍被已安装加载项使用", removed["reason"])

    async def test_recorder_apply_write_restart_readback_and_rollback(self):
        config = self.base / "configuration.yaml"
        config.write_text("default_config:\n\nrecorder:\n  purge_keep_days: 10\n  db_url: sqlite:///x\n")
        self.ops.RECORDER_CONFIG = str(config)
        self.ops.RECORDER_DB = str(self.base / "absent.db")
        restarts = []

        async def cli(argv, timeout=5):
            if argv[:3] == ["/usr/bin/ha", "core", "restart"]:
                restarts.append(argv)
                return {}
            if argv[:3] == ["/usr/bin/ha", "core", "info"]:
                return {"version": "2026.12.3"}
            raise Rejected("unexpected argv")

        self.ops._cli_data = cli
        self.ops._managed_state = AsyncMock(return_value={"Running": True, "Restarting": False,
                                                          "StartedAt": "2026-01-01T00:00:01Z"})
        preview = await self.call("recorder.preview", days=14)
        self.assertTrue(preview["ok"], preview)
        applied = await self.call("recorder.apply", token=preview["token"], confirm=True)
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["purge_keep_days"], 14)
        content = config.read_text()
        self.assertIn("purge_keep_days: 14", content)
        self.assertIn("db_url: sqlite:///x", content)
        self.assertEqual(len(restarts), 1)

        original = config.read_text()
        self.ops._cli_data = AsyncMock(side_effect=[Rejected("core restart failed"), {}])
        preview = await self.call("recorder.preview", days=60)
        applied = await self.call("recorder.apply", token=preview["token"], confirm=True)
        self.assertFalse(applied["ok"])
        self.assertTrue(applied["rolled_back"])
        self.assertEqual(config.read_text(), original)

    async def test_recorder_inline_include_rejected(self):
        config = self.base / "configuration.yaml"
        config.write_text("recorder: !include recorder.yaml\n")
        self.ops.RECORDER_CONFIG = str(config)
        result = await self.call("recorder.status")
        self.assertFalse(result["ok"])
        self.assertIn("!include", result["reason"])

    async def test_time_sync_production_readback(self):
        async def run(argv, timeout=15):
            if argv[:2] == ["/usr/bin/systemctl", "restart"]:
                self.assertEqual(argv[2], "systemd-timesyncd.service")
                return ""
            if argv[0] == "/usr/bin/timedatectl":
                return "yes\n"
            raise Rejected("unexpected binary")

        self.ops.runner.run = run
        result = await self.call("time.sync", confirm=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["synchronized"])

    async def test_journal_clean_production_freed_readback(self):
        outputs = iter(["Archived and active journals take up 72.3M in the file system.\n", "",
                        "Archived and active journals take up 30.0M in the file system.\n"])
        calls = []

        async def run(argv, timeout=15):
            calls.append(argv)
            return next(outputs)

        self.ops.runner.run = run
        preview = await self.call("journal.preview", mode="time", value=7)
        self.assertTrue(preview["ok"], preview)
        cleaned = await self.call("journal.clean", token=preview["token"], confirm=True)
        self.assertTrue(cleaned["ok"], cleaned)
        self.assertEqual(calls[1], ["/usr/bin/journalctl", "--vacuum-time=7d"])
        self.assertEqual(cleaned["freed_bytes"], int(72.3 * 1024**2) - int(30.0 * 1024**2))

    async def test_supervisor_recover_production_readback(self):
        self.ops._ha = AsyncMock(return_value={"ok": True})
        self.ops._cli_data = AsyncMock(return_value={})
        names = ["/hassio_supervisor"] + [f"/hassio_{plugin}" for plugin in Containers.PLUGINS]
        self.ops.containers._items = AsyncMock(return_value=[
            {"Name": name, "State": {"Running": True}} for name in names])
        result = await self.call("supervisor.recover", confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["steps"], ["restart", "repair"])
        self.assertEqual(len(result["containers"]), 6)
        self.ops._ha = AsyncMock(return_value={"status": "unknown", "reason": "not ready"})
        failed = await self.call("supervisor.recover", confirm=True)
        self.assertFalse(failed["ok"])

    async def test_supervisor_recover_tolerates_absent_optional_plugin(self):
        self.ops._ha = AsyncMock(return_value={"ok": True})
        self.ops._cli_data = AsyncMock(return_value={})
        names = ["/hassio_supervisor", "/hassio_cli", "/hassio_dns", "/hassio_audio", "/hassio_observer"]
        self.ops.containers._items = AsyncMock(return_value=[
            {"Name": name, "State": {"Running": True}} for name in names])
        result = await self.call("supervisor.recover", confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(result["containers"]), 5)
        self.assertNotIn("hassio_multicast", [row["name"] for row in result["containers"]])

    async def test_netcheck_without_targets_returns_explicit_empty(self):
        self.ops.runner.run = AsyncMock(side_effect=Rejected("offline"))
        self.ops._read_root_file = Mock(side_effect=Rejected("absent"))
        self.ops._daemon_config = Mock(side_effect=Rejected("absent"))
        result = await self.call("netcheck.run")
        self.assertTrue(result["ok"])
        self.assertEqual(result["targets"], [])
        self.assertIn("未发现", result["reason"])

    async def test_engine_image_remove_validates_identity_before_socket(self):
        engine = Engine()
        with self.assertRaises(Rejected):
            await engine.image_remove("sha256:short")


if __name__ == "__main__":
    unittest.main()
