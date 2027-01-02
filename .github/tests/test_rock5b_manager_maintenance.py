"""Maintenance capabilities added to the root manager (#15-#22): isolated fixtures only."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
sys.path.insert(0, str(SOURCE))
from haos_manager.broker import Broker, OPERATIONS, SYNC_OPERATIONS
from haos_manager.containers import FIXTURE_ID, MANAGED_ID
from haos_manager.host import Rejected
from haos_manager.operations import Operations
from haos_manager.tasks import Tasks

DANGLING = "sha256:" + "3" * 64


class MaintenanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="manager-maintenance-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.ops = Operations(self.base / "never-created", fixture=True)
        self.engine = self.ops.containers.engine
        self.now = 100.0
        self.ops.containers.clock = lambda: self.now

    async def call(self, operation, **params):
        return await self.ops.dispatch(operation, params)

    def production(self):
        self.ops.fixture = False
        self.ops.runner.run = AsyncMock()
        self.ops.ota_runner.run = AsyncMock()
        self.ops._ota_install = AsyncMock()

    def cli_router(self, routes):
        """Answer `ha` CLI calls by argv markers instead of call order."""
        async def run(argv, timeout=5):
            for markers, data in routes:
                if all(part in argv for part in markers):
                    return json.dumps({"result": "ok", "data": data() if callable(data) else data})
            raise Rejected("unexpected CLI call " + " ".join(argv))
        self.ops.runner.run = AsyncMock(side_effect=run)
        return run

    # ---- #16 Docker cleanup ----
    async def test_disk_scan_lists_each_item_and_prune_frees_space_with_df_readback(self):
        scan = await self.call("disk.scan")
        self.assertTrue(scan["ok"], scan)
        rows = {row["type"]: row for row in scan["items"]}
        self.assertEqual(set(rows), {"build_cache", "dangling_image"})
        self.assertEqual(rows["dangling_image"]["id"], DANGLING)
        self.assertEqual(rows["dangling_image"]["reclaimable_bytes"], 8192)
        self.assertEqual(rows["build_cache"]["reclaimable_bytes"], 4096)  # in-use cache record excluded
        self.assertEqual(scan["estimated_bytes"], 12288)
        self.assertEqual([row["id"] for row in scan["protected"]], ["sha256:" + "1" * 64, "sha256:" + "2" * 64])
        for params in ({"token": scan["token"], "confirm": False}, {"token": scan["token"]}):
            self.assertFalse((await self.call("disk.prune", **params))["ok"])
        result = await self.call("disk.prune", token=scan["token"], confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual({row["type"] for row in result["removed"]}, {"build_cache", "dangling_image"})
        self.assertEqual(result["freed_bytes"], 12288)
        self.assertEqual(result["usage_before"], {"layers_bytes": 40960, "build_cache_bytes": 4096})
        self.assertEqual(result["usage_after"], {"layers_bytes": 32768, "build_cache_bytes": 0})
        self.assertEqual(result["cache_reclaimed_bytes"], 4096)
        self.assertNotIn(DANGLING, {row["Id"] for row in await self.engine.image_list()})
        self.assertEqual(len(self.engine.images), 2)  # approved images stay
        self.assertEqual([entry["ID"] for entry in self.engine.build_cache], ["fixture-cache-2"])
        self.assertFalse((await self.call("disk.prune", token=scan["token"], confirm=True))["ok"])
        empty = await self.call("disk.scan")
        self.assertTrue(empty["ok"])
        self.assertEqual(empty["items"], [])
        self.assertEqual((await self.call("disk.prune", token=empty["token"], confirm=True))["freed_bytes"], 0)

    async def test_disk_prune_refuses_changed_or_newly_protected_targets_and_scans_gate_docker(self):
        scan = await self.call("disk.scan")
        self.engine.containers[MANAGED_ID]["Image"] = DANGLING
        result = await self.call("disk.prune", token=scan["token"], confirm=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["removed"], [])
        self.assertNotIn(("image_remove", DANGLING), self.engine.calls)
        await self.call("demo.scenario", name="docker-offline")
        self.assertTrue((await self.call("disk.scan"))["readonly"])
        self.assertTrue((await self.call("disk.prune", token="x", confirm=True))["readonly"])

    async def test_disk_clean_reports_freed_filesystem_bytes_and_previews_list_items(self):
        await self.ops.dispatch("container.adopt", {"id": FIXTURE_ID, "confirm": True})
        free = iter([50 * 1024**3, 50 * 1024**3 + 4096])
        self.ops.containers.disks = lambda: [{"id": "data", "free_bytes": next(free)}]
        preview = await self.call("disk.preview", ids=[FIXTURE_ID])
        self.assertEqual(preview["items"], [{"type": "stopped_container", "id": FIXTURE_ID, "reclaimable_bytes": 4096}])
        self.assertEqual(preview["estimated_bytes"], 4096)
        result = await self.call("disk.clean", token=preview["token"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["freed_bytes"], 4096)
        images = await self.call("images.preview", ids=[DANGLING])
        self.assertEqual(images["items"][0]["type"], "dangling_image")
        self.assertEqual(images["items"][0]["reclaimable_bytes"], 8192)

    # ---- #15 Recorder maintenance ----
    async def test_recorder_maintain_fixture_contract_and_validation(self):
        for action in ("analyze", "reindex"):
            result = await self.call("recorder.maintain", action=action, confirm=True)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["db_bytes_before"], 393216)
            self.assertTrue(result["integrity_ok"])
            self.assertIn("阻塞", result["reason"])
        for params in ({"action": "analyze", "confirm": False}, {"action": "vacuum", "confirm": True},
                       {"action": "analyze"}, {"action": "reindex", "confirm": True, "db": "/x"}):
            self.assertFalse((await self.call("recorder.maintain", **params))["ok"])
        await self.call("demo.scenario", name="docker-offline")
        self.assertFalse((await self.call("recorder.maintain", action="analyze", confirm=True))["ok"])
        self.assertIn("recorder.maintain", OPERATIONS)

    async def test_recorder_maintain_runs_fixed_script_in_core_container_and_reports_integrity(self):
        self.production()
        core = AsyncMock(return_value=MANAGED_ID)
        exec_mock = AsyncMock(return_value={"ok": True, "db_bytes_before": 100, "db_bytes_after": 96,
                                            "integrity_ok": True, "quick_check_rows": 1, "elapsed_seconds": 0.5})
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            self.ops._core_container, self.ops._docker_exec = core, exec_mock
            result = await self.call("recorder.maintain", action="reindex", confirm=True)
            self.assertTrue(result["ok"], result)
            self.assertEqual((result["db_bytes_before"], result["db_bytes_after"]), (100, 96))
            self.assertTrue(result["integrity_ok"])
            exec_mock.assert_awaited_once_with(MANAGED_ID, "reindex", Operations.RECORDER_MAINTAIN_TIMEOUT)
            self.assertNotIn("shell", Operations.RECORDER_MAINTAIN_SCRIPT)
            self.assertIn("PRAGMA quick_check", Operations.RECORDER_MAINTAIN_SCRIPT)
            exec_mock.return_value = {"ok": True, "integrity_ok": False, "quick_check_rows": 2}
            result = await self.call("recorder.maintain", action="analyze", confirm=True)
            self.assertFalse(result["ok"])
            self.assertFalse(result["integrity_ok"])
            exec_mock.side_effect = TimeoutError()
            result = await self.call("recorder.maintain", action="analyze", confirm=True)
            self.assertEqual(result["status"], "unknown")
            exec_mock.side_effect = None
            core.return_value = None
            exec_mock.reset_mock()
            result = await self.call("recorder.maintain", action="analyze", confirm=True)
            self.assertFalse(result["ok"])
            exec_mock.assert_not_awaited()
            with patch("haos_manager.operations.os.geteuid", return_value=1000):
                self.assertTrue((await self.call("recorder.maintain", action="analyze", confirm=True))["readonly"])

    # ---- #17 Core pinned upgrade ----
    async def test_core_upgrade_fixture_refuses_downgrade_and_pinned_version_format(self):
        for params in ({"version": "2026.12.1", "confirm": False}, {"version": "2026.12", "confirm": True},
                       {"version": "2026.12.1b1", "confirm": True}, {"version": "2026.12.1;id", "confirm": True},
                       {"version": "2026.12.1", "confirm": True, "channel": "beta"}):
            self.assertFalse((await self.call("core.upgrade", **params))["ok"])
        same = await self.call("core.upgrade", version="2026.11.3", confirm=True)
        self.assertFalse(same["ok"])
        lower = await self.call("core.upgrade", version="2026.10.9", confirm=True)
        self.assertFalse(lower["ok"])
        self.assertIn("降级", lower["reason"])
        result = await self.call("core.upgrade", version="2026.12.1", confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["version_before"], result["version"]), ("2026.11.3", "2026.12.1"))
        self.assertEqual(result["backup_state"], "complete")
        self.assertIn("不会自动降级", result["reason"])
        await self.call("demo.scenario", name="ha-offline")
        unavailable = await self.call("core.upgrade", version="2026.12.2", confirm=True)
        self.assertEqual((unavailable["ok"], unavailable["status"]), (False, "unavailable"))
        self.assertIn("Docker", unavailable["reason"])
        self.assertEqual(self.ops._fixture_core_version, "2026.12.1")  # nothing changed
        self.assertNotIn("core.auto_update", OPERATIONS)

    async def test_core_upgrade_reads_back_until_target_and_reports_timeout_as_failure(self):
        self.production()
        self.ops._supports = AsyncMock(return_value=True)
        self.ops._managed_state = AsyncMock(return_value={"Running": True, "Health": {"Status": "healthy"}, "Status": "running"})
        self.core_upgrade_cli()
        self.ops._cli_data = AsyncMock(side_effect=self._backup_cli([], self.ops._cli_data))
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            result = await self.call("core.upgrade", version="2026.12.1", confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["version_before"], "2026.11.3")
        self.assertEqual(result["backup_name"], "pre-core.upgrade-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()))
        update = [call.args[0] for call in self.ops.runner.run.await_args_list if "update" in call.args[0]]
        self.assertEqual(update, [["/usr/bin/ha", "core", "update", "--no-progress", "--raw-json", "--version", "2026.12.1"]])
        # Target never shows up in the readback: explicit failure, never a claimed success.
        self.ops.runner.run.reset_mock()
        self.core_upgrade_cli(reach_target=False)
        with patch("haos_manager.operations.os.geteuid", return_value=0), \
                patch.object(Operations, "CORE_UPGRADE_WAIT", 0), patch("asyncio.sleep", AsyncMock()):
            result = await self.call("core.upgrade", version="2026.12.1", confirm=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["version"], "2026.11.3")
        self.assertIn("不一致", result["reason"])
        self.assertIn("不会自动降级", result["reason"])
        # A readback that does carry a false health flag is never reported as a success.
        self.ops.runner.run.reset_mock()
        self.core_upgrade_cli(health=False)
        with patch("haos_manager.operations.os.geteuid", return_value=0), \
                patch.object(Operations, "CORE_UPGRADE_WAIT", 0), patch("asyncio.sleep", AsyncMock()):
            result = await self.call("core.upgrade", version="2026.12.1", confirm=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "timeout")
        # The Supervisor rejects an unpublished version synchronously: report that rejection instead of
        # waiting for a version change that cannot happen.
        async def rejected(argv, timeout=5):
            if "core" in argv and "update" in argv:
                return json.dumps({"result": "error", "message": "Downloading Home Assistant version 2026.12.9 failed synthetic-secret",
                                   "error_key": "homeassistant_update_image_error"})
            if "core" in argv and "info" in argv:
                return json.dumps({"result": "ok", "data": {"version": "2026.11.3", "healthy": True}})
            raise Rejected("unexpected CLI call " + " ".join(argv))

        self.ops.runner.run = AsyncMock(side_effect=rejected)
        self.ops._cli_data = AsyncMock(side_effect=self._backup_cli(
            [], lambda argv, timeout=5: Operations._cli_data(self.ops, argv, timeout=timeout)))
        with patch("haos_manager.operations.os.geteuid", return_value=0), \
                patch.object(Operations, "CORE_UPGRADE_WAIT", 0):
            result = await self.call("core.upgrade", version="2026.12.9", confirm=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["target"], "2026.12.9")
        self.assertEqual(result["backup_state"], "complete")
        self.assertIn("拒绝了升级请求", result["reason"])
        self.assertNotIn("synthetic-secret", json.dumps(result))

    def core_upgrade_cli(self, reach_target=True, health=None):
        """`ha core info` reports the target only after `ha core update` ran.

        The installed CLI emits no health flag for Core; `health` adds one explicitly."""
        state = {"updated": False}

        async def run(argv, timeout=5):
            if "core" in argv and "update" in argv:
                state["updated"] = True
                return json.dumps({"result": "ok", "data": {}})
            if "core" in argv and "info" in argv:
                version = "2026.12.1" if state["updated"] and reach_target else "2026.11.3"
                info = {"version": version, **({} if health is None else {"healthy": health})}
                return json.dumps({"result": "ok", "data": info})
            raise Rejected("unexpected CLI call " + " ".join(argv))

        self.ops.runner.run = AsyncMock(side_effect=run)
        return run

    @staticmethod
    def _backup_cli(created, fallback=None, never_list=False):
        """Backup list/new answers for _pre_backup; other calls use the real CLI adapter."""
        async def cli(argv, timeout=5):
            if "backups" not in argv:
                if fallback is not None:
                    return await fallback(argv, timeout=timeout)
                raise Rejected("unexpected CLI call " + " ".join(argv))
            if never_list:
                return {"backups": []}
            if "new" in argv:
                created.append({"slug": "pre-slug", "name": argv[argv.index("--name") + 1], "type": "partial"})
                return {"slug": "pre-slug"}
            return {"backups": list(created)}
        return cli

    # ---- #20 automatic backup before dangerous operations ----
    async def test_pre_backup_blocks_on_failure_unless_skipped_and_reports_state(self):
        with patch("haos_manager.operations.time.strftime", return_value="20261225-120000"):
            result = await self.call("ota.install", version="18.5.0.2", confirm=True)
            self.assertTrue(result["ok"], result)
            self.assertEqual((result["backup_slug"], result["backup_name"], result["backup_state"]),
                             (self.ops._fixture_backups[0]["slug"], "pre-ota.install-20261225-120000", "complete"))
            self.assertEqual(len(self.ops._fixture_backups), 1)
            result = await self.call("ota.install", version="18.5.0.2", confirm=True)
            self.assertEqual(result["backup_state"], "existing")  # same second, same name
            self.assertEqual(len(self.ops._fixture_backups), 1)
        self.ops._fixture_pre_backup_failure = True
        blocked = await self.call("ota.install", version="18.5.0.2", confirm=True)
        self.assertFalse(blocked["ok"])
        self.assertIsNone(blocked["backup_slug"])
        self.assertEqual(blocked["backup_state"], "failed")
        self.assertTrue((await self.call("ota.install", version="18.5.0.2", confirm=True, skip_backup=True))["ok"])
        self.assertFalse((await self.call("ota.install", version="18.5.0.2", confirm=True, skip_backup="yes"))["ok"])
        self.ops._fixture_pre_backup_failure = False
        await self.call("demo.scenario", name="supervisor-offline")
        url = {"url": "https://github.com/x/y.raucb", "sha256": "a" * 64, "version": "18.5.dev1", "confirm": True}
        self.assertFalse((await self.call("ota.url_install", **url))["ok"])
        self.assertTrue((await self.call("ota.url_install", skip_backup=True, **url))["ok"])

    # ---- #25 URL OTA from a GitHub release link (redirect + fake-IP DNS) ----
    async def test_url_ota_follows_validated_redirects_and_installs_in_production(self):
        class Proc:
            def __init__(self, report=b""):
                self.returncode, self.pid = 0, 0
                self.stdout = types.SimpleNamespace(read=AsyncMock(return_value=report))
                self.wait = AsyncMock(return_value=0)

        def spawn(hops, get_report=b"200"):
            async def run(*argv, **kwargs):
                self.spawns.append(list(argv))
                if "--head" in argv:
                    status, location = hops.pop(0)
                    header = "HTTP/2 %d\r\n" % status + (("location: " + location + "\r\n") if location else "")
                    return Proc(header.encode())
                if argv[1] == "install":
                    return Proc()
                Path(argv[argv.index("--output") + 1]).write_bytes(b"bundle")
                return Proc(get_report)
            return run

        async def url_ota(hops, report=b"200"):
            with patch("haos_manager.operations.os.geteuid", return_value=0), \
                 patch.object(Operations, "_resolve_public", AsyncMock()) as resolve, \
                 patch("asyncio.create_subprocess_exec", side_effect=spawn(hops, report)):
                result = await self.call("ota.url_install", url=self.start, sha256=self.sha,
                                         version="18.5.dev20261225", confirm=True, skip_backup=True)
            return result, resolve

        self.spawns = []
        self.production()
        self.ops.state_dir.mkdir()
        self.start = "https://github.com/o/r/releases/download/t/a.raucb"
        self.sha = hashlib.sha256(b"bundle").hexdigest()
        cdn = "https://release-assets.githubusercontent.com/asset?sig=1"
        result, resolve = await url_ota([(302, cdn), (200, None)])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "installed_pending_reboot")
        self.assertEqual([argv[0] for argv in self.spawns],
                         ["/usr/bin/curl", "/usr/bin/curl", "/usr/bin/curl", "/usr/bin/rauc"])
        self.assertEqual([argv[-1] for argv in self.spawns[:2]], [self.start, cdn])
        get = self.spawns[2]
        self.assertEqual(get[-1], cdn)
        self.assertEqual(get[get.index("--max-redirs") + 1], "0")
        self.assertIn("%{http_code}", get)
        self.assertEqual([call.args[0] for call in resolve.await_args_list],
                         ["github.com", "release-assets.githubusercontent.com"])
        self.spawns = []
        result, _ = await url_ota([(302, "https://10.0.0.1/a.raucb")])
        self.assertFalse(result.get("ok"), result)
        self.assertEqual([argv[0] for argv in self.spawns], ["/usr/bin/curl"])  # nothing downloaded
        self.spawns = []
        result, _ = await url_ota([(302, cdn), (200, None)], b"302")
        self.assertEqual(result["status"], "unknown", result)  # target redirected again at download time
        self.assertFalse(result.get("ok"), result)

    async def test_pre_backup_covers_ha_core_update_and_container_rebuild_in_fixture(self):
        result = await self.call("ha.action", target="core", action="update")
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["backup_name"].startswith("pre-ha.action-core-update-"))
        self.assertEqual(result["backup_state"], "complete")
        self.ops._fixture_pre_backup_failure = True
        result = await self.call("ha.action", target="core", action="update")
        self.assertFalse(result["ok"])
        self.assertNotIn("data", result)
        self.ops._fixture_pre_backup_failure = False
        await self.ops.dispatch("container.adopt", {"id": FIXTURE_ID, "confirm": True})
        preview = await self.ops.dispatch("container.preview", {"id": FIXTURE_ID,
                                                                 "image": "example.invalid/rock5b/demo@sha256:" + "2" * 64})
        rebuilt = await self.call("container.rebuild", token=preview["token"])
        self.assertTrue(rebuilt["ok"], rebuilt)
        self.assertEqual(rebuilt["backup_state"], "complete")
        self.assertFalse((await self.call("ha.action", target="core", action="update", skip_backup="true"))["ok"])

    async def test_pre_backup_production_reads_list_until_complete_and_never_continues_unverified(self):
        self.production()
        self.ops._supports = AsyncMock(return_value=True)
        real_cli = self.ops._cli_data
        self.core_upgrade_cli()
        self.ops._managed_state = AsyncMock(return_value={"Running": True, "Health": {"Status": "healthy"}, "Status": "running"})
        self.ops._cli_data = AsyncMock(side_effect=self._backup_cli([], real_cli))
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            result = await self.call("core.upgrade", version="2026.12.1", confirm=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["backup_state"], "complete")
        self.assertEqual(result["backup_slug"], "pre-slug")
        new = [call.args[0] for call in self.ops._cli_data.await_args_list if "new" in call.args[0]]
        self.assertEqual(new, [["/usr/bin/ha", "backups", "new", "--name", result["backup_name"],
                                "--folders", "homeassistant", "--no-progress", "--raw-json"]])
        self.ops._cli_data = AsyncMock(side_effect=self._backup_cli([], real_cli, never_list=True))
        self.core_upgrade_cli(reach_target=False)  # fresh board: current version is still the old one
        with patch("haos_manager.operations.os.geteuid", return_value=0), \
                patch.object(Operations, "PRE_BACKUP_BUDGET", 0), patch("asyncio.sleep", AsyncMock()):
            result = await self.call("core.upgrade", version="2026.12.1", confirm=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["backup_state"], "failed")
        self.assertFalse(any("update" in call.args[0] for call in self.ops.runner.run.await_args_list))
        async def unreadable_backups(argv, timeout=5):  # Core version readable, backup list not
            if "backups" in argv:
                raise Rejected("offline")
            return await real_cli(argv, timeout=timeout)
        self.ops._cli_data = AsyncMock(side_effect=unreadable_backups)
        self.core_upgrade_cli(reach_target=False)
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            result = await self.call("core.upgrade", version="2026.12.1", confirm=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["backup_state"], "failed")
        self.assertIn("备份列表不可读", result["reason"])

    # ---- #19 Supervisor update channel ----
    async def test_supervisor_channels_fixture_contract_and_validation(self):
        listing = await self.call("supervisor.channels")
        self.assertEqual(listing["current"], "stable")
        self.assertEqual([row["name"] for row in listing["channels"]], ["stable", "beta", "dev"])
        for params in ({"channel": "beta", "confirm": False}, {"channel": "rc", "confirm": True}, {"confirm": True}):
            self.assertFalse((await self.call("supervisor.channel", **params))["ok"])
        switched = await self.call("supervisor.channel", channel="beta", confirm=True)
        self.assertTrue(switched["ok"], switched)
        self.assertEqual((switched["channel_before"], switched["current"]), ("stable", "beta"))
        self.assertIn("Supervisor 自身", switched["reason"])
        self.assertEqual((await self.call("supervisor.channels"))["current"], "beta")
        self.assertFalse((await self.call("supervisor.channel", channel="beta", confirm=True))["ok"])
        await self.call("demo.scenario", name="cli-offline")
        self.assertTrue((await self.call("supervisor.channel", channel="stable", confirm=True))["readonly"])

    async def test_supervisor_channel_production_reads_back_and_restores_on_mismatch(self):
        self.production()
        self.ops._supports = AsyncMock(return_value=True)
        current = {"channel": "stable"}
        apply_options = [True]

        async def cli(argv, timeout=5):
            if "supervisor" not in argv or "--no-progress" not in argv:
                raise Rejected("unexpected CLI call " + " ".join(argv))
            if "options" in argv and apply_options[0]:
                current["channel"] = argv[3].split("=", 1)[1]
            return json.dumps({"result": "ok", "data": dict(current)})

        self.ops.runner.run = AsyncMock(side_effect=cli)
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            self.assertEqual((await self.call("supervisor.channels"))["current"], "stable")
            result = await self.call("supervisor.channel", channel="beta", confirm=True)
            self.assertTrue(result["ok"], result)
            self.assertEqual((result["channel_before"], result["current"]), ("stable", "beta"))
            apply_options[0] = False  # Supervisor keeps reporting beta: readback mismatch, restore attempted
            result = await self.call("supervisor.channel", channel="dev", confirm=True)
            self.assertFalse(result["ok"])
            self.assertEqual(result["current"], "beta")
            self.assertTrue(result["restored"])
        options = [call.args[0] for call in self.ops.runner.run.await_args_list if "options" in call.args[0]]
        self.assertEqual(options, [["/usr/bin/ha", "supervisor", "options", f"--channel={value}",
                                    "--no-progress", "--raw-json"] for value in ("beta", "dev", "beta")])
        self.assertIn("supervisor.channels", SYNC_OPERATIONS)
        self.assertNotIn("supervisor.channel", SYNC_OPERATIONS)

    # ---- #21 periodic health samples and histories ----
    async def test_health_history_keeps_128_and_returns_newest_50(self):
        seeded = await self.call("health.history")
        self.assertTrue(seeded["fixture"])
        for index in range(130):
            self.ops.record_health({"time": float(index), "status": "ok", "issues": []})
        history = await self.call("health.history")
        self.assertTrue(history["ok"])
        self.assertEqual(history["total"], 128)
        self.assertEqual([entry["time"] for entry in history["entries"]][-1], 129.0)
        self.assertEqual(len(history["entries"]), 50)
        self.assertEqual(history["interval_seconds"], 300)
        for params in ({"limit": 5}, {"x": 1}):
            self.assertFalse((await self.call("health.history", **params))["ok"])

    async def test_repair_history_filters_broker_audit_entries(self):
        broker = Broker(self.base, os.geteuid(), self.ops, fixture=True)
        self.assertEqual(self.ops.audit_history, broker.audit_history)
        audit = self.base / "audit.jsonl"
        audit.write_text("".join(json.dumps({"time": index, "operation": name, "success": index % 2 == 0}) + "\n"
                                for index, name in enumerate(["repair.check", "auth.login", "repair.apply", "supervisor.recover", "repair.status"])))
        os.chmod(audit, 0o600)
        self.assertTrue(audit.stat().st_mode & 0o600)
        entries = broker.audit_history(Operations.REPAIR_OPERATIONS, 50)
        self.assertEqual([(row["operation"], row["status"]) for row in entries],
                         [("repair.check", "success"), ("repair.apply", "success"), ("supervisor.recover", "failure")])
        self.ops.fixture = False  # the injected broker reader replaces the fixture sample
        history = await self.call("repair.history")
        self.assertTrue(history["ok"], history)
        self.assertEqual(len(history["entries"]), 3)
        self.assertNotIn("repair.status", {row["operation"] for row in history["entries"]})
        os.chmod(audit, 0o644)
        self.assertEqual(broker.audit_history(Operations.REPAIR_OPERATIONS, 50), [])
        self.ops.audit_history = None
        self.assertFalse((await self.call("repair.history"))["ok"])

    async def test_broker_health_loop_records_failures_without_raising(self):
        broker = Broker(self.base, os.geteuid(), self.ops, fixture=True)
        self.ops.health_sample = AsyncMock(side_effect=RuntimeError("docker gone"))
        with patch.object(Broker, "HEALTH_START_DELAY", 0), patch.object(Broker, "HEALTH_INTERVAL", 3600):
            loop = asyncio.create_task(broker._health_loop())
            try:
                for _ in range(100):
                    if len(self.ops.store.read(Operations.HEALTH_HISTORY, [])) >= 1:
                        break
                    await asyncio.sleep(0.01)
            finally:
                loop.cancel()
                await asyncio.gather(loop, return_exceptions=True)
        entries = (await self.call("health.history"))["entries"]
        self.assertEqual(entries[-1]["status"], "error")
        self.assertIn("RuntimeError", entries[-1]["reason"])
        self.ops.health_sample = AsyncMock(return_value={"time": 1, "status": "degraded", "issues": ["x"]})
        with patch.object(Broker, "HEALTH_START_DELAY", 0), patch.object(Broker, "HEALTH_INTERVAL", 3600):
            loop = asyncio.create_task(broker._health_loop())
            try:
                for _ in range(100):
                    if len(self.ops.store.read(Operations.HEALTH_HISTORY, [])) >= 2:
                        break
                    await asyncio.sleep(0.01)
            finally:
                loop.cancel()
                await asyncio.gather(loop, return_exceptions=True)
        self.assertEqual((await self.call("health.history"))["total"], 2)

    async def test_broker_core_pip_loop_survives_errors_and_cancels_cleanly(self):
        self.assertTrue({"pip.status", "pip.preview"} <= SYNC_OPERATIONS)
        self.assertTrue({"pip.status", "pip.preview", "pip.apply", "pip.rollback"} <= OPERATIONS)
        self.assertFalse({"pip.apply", "pip.rollback"} & SYNC_OPERATIONS)
        broker = Broker(self.base, os.geteuid(), self.ops, fixture=True)
        calls = 0

        async def reconcile():
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise RuntimeError("core restarting")
            return {"ok": True}

        self.ops.reconcile_core_pip = AsyncMock(side_effect=reconcile)
        with patch.object(Broker, "PIP_RECONCILE_START_DELAY", 0), \
                patch.object(Broker, "PIP_RECONCILE_INTERVAL", 0.01), \
                patch("builtins.print") as printed:
            loop = asyncio.create_task(broker._core_pip_loop())
            try:
                for _ in range(100):
                    if self.ops.reconcile_core_pip.await_count >= 3:
                        break
                    await asyncio.sleep(0.01)
            finally:
                loop.cancel()
                await asyncio.gather(loop, return_exceptions=True)
        self.assertGreaterEqual(self.ops.reconcile_core_pip.await_count, 3)
        self.assertTrue(loop.cancelled())
        failures = [call for call in printed.call_args_list
                    if "Core pip 源自动对账失败：RuntimeError: core restarting" in str(call.args[0])]
        self.assertEqual(len(failures), 1)
        self.assertIs(failures[0].kwargs.get("file"), sys.stderr)

    async def test_health_sample_fixture_shape_and_tasks_budget(self):
        sample = await self.ops.health_sample({})
        self.assertEqual(sample["status"], "ok")
        self.assertIn("temperature", sample)
        self.assertIn("ntp", sample)
        tasks = Tasks(self.base, lambda operation, success: None, {"ota.install": 420, "bad": "x", "small": 1})
        self.assertEqual(tasks.budgets, {"ota.install": 420})

    # ---- #22 Supervisor jobs ----
    async def test_jobs_status_fixture_and_production_mapping(self):
        jobs = await self.call("jobs.status")
        self.assertTrue(jobs["ok"], jobs)
        self.assertEqual(jobs["jobs"][0]["phase"], "拉取/安装")
        self.assertFalse((await self.call("jobs.status", extra=1))["ok"])
        self.production()
        self.cli_router([(("jobs", "info"), {"jobs": [
            {"uuid": "a", "name": "backup_manager_partial", "reference": "backup", "progress": 50, "stage": "do_backup", "done": False, "errors": []},
            {"uuid": "b", "name": "addon_update", "reference": "core_ssh", "progress": 100, "stage": None, "done": True, "errors": []},
            {"uuid": "c", "name": "core_update", "reference": "core", "progress": 10, "stage": "docker_interface_install", "done": False,
             "errors": [{"type": "DockerError", "message": "token=secret"}]}]})])
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            result = await self.call("jobs.status")
        self.assertEqual([job["phase"] for job in result["jobs"]], ["备份/恢复", "已完成", "失败"])
        self.assertEqual(result["running"], 2)
        self.assertNotIn("secret", result["jobs"][2]["errors"][0]["message"])
        self.assertEqual(result["jobs"][1]["stage"], None)

    # ---- #20 IPv6 ----
    async def test_network_ipv6_preview_apply_confirm_flow(self):
        params = {"interface": "eth0", "method": "static", "address": "192.168.1.5/24", "ipv6_method": "manual",
                  "ipv6_address": "fd00::10", "ipv6_prefix_length": 64, "ipv6_gateway": "fd00::1", "ipv6_dns": ["fd00::53"]}
        preview = await self.call("network.preview", **params)
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["changes"]["ipv6_method"], "static")
        self.assertEqual(preview["changes"]["ipv6_address"], "fd00::10/64")
        self.assertEqual(preview["changes"]["ipv6_gateway"], "fd00::1")
        applied = await self.call("network.apply", token="fixture", confirm=True)
        self.assertTrue(applied["ok"], applied)
        confirmed = await self.call("network.confirm", token="eth0", confirm=True)
        self.assertTrue(confirmed["ok"], confirmed)
        static = {"ipv6_method": "manual", "ipv6_address": "fd00::10"}
        for change in ({"ipv6_method": "auto", "ipv6_address": "fd00::10"}, {"ipv6_address": "fd00::10"},
                       {"ipv6_method": "manual"}, {**static, "ipv6_address": "nope"},
                       {**static, "ipv6_prefix_length": 0}, {**static, "ipv6_prefix_length": 129},
                       {**static, "ipv6_prefix_length": "64"}, {**static, "ipv6_address": "fd00::10/64"},
                       {**static, "ipv6_gateway": "192.168.1.1"}, {**static, "ipv6_gateway": "fe80::1%eth0"},
                       {**static, "ipv6_dns": ["fd00::53", "1.1.1.1"]}, {**static, "ipv6_dns": []},
                       {**static, "ipv6_dns": ["fd00::53", "fd00::54", "fd00::55"]}):
            with self.subTest(change=change):
                bad = {"interface": "eth0", "method": "static", "address": "192.168.1.5/24", **change}
                self.assertFalse((await self.call("network.preview", **bad))["ok"])
        argv = Operations._network_update_argv("eth0", "static", "192.168.1.5/24", ipv6_method="static",
                                               ipv6_address="fd00::10/64", ipv6_gateway="fd00::1", ipv6_dns=["fd00::53"])
        self.assertEqual(argv, ["/usr/bin/ha", "network", "update", "eth0", "--ipv4-method", "static",
                                "--no-progress", "--raw-json", "--ipv4-address", "192.168.1.5/24",
                                "--ipv6-method", "static", "--ipv6-address", "fd00::10/64",
                                "--ipv6-gateway", "fd00::1", "--ipv6-nameserver", "fd00::53"])
        self.assertNotIn("--ipv6-method", Operations._network_update_argv("eth0", "auto"))
        self.assertEqual(Operations._network_update_argv("eth0", ipv6_method="disabled"),
                         ["/usr/bin/ha", "network", "update", "eth0", "--no-progress", "--raw-json",
                          "--ipv6-method", "disabled"])
        ipv6_only = await self.call("network.preview", interface="eth0", ipv6_method="disabled")
        self.assertEqual(ipv6_only["changes"], {"interface": "eth0", "ipv6_method": "disabled"})

    async def test_network_ipv6_status_rows_rollback_and_confirm_readback(self):
        official = {"interfaces": [
            {"interface": "eth0", "type": "ethernet", "connected": True, "primary": True,
             "ipv4": {"method": "auto", "address": ["192.168.1.5/24"], "gateway": "192.168.1.1", "nameservers": ["192.168.1.1"]},
             "ipv6": {"method": "static", "address": ["fd00::10/64"], "gateway": "fd00::1", "nameservers": ["fd00::53"]}},
            {"interface": "eth1", "type": "ethernet", "connected": False, "primary": False, "ipv4": {"method": "dhcp"}}]}
        self.ops._diagnostic_cli = AsyncMock(side_effect=lambda *args: official)
        self.ops._network = AsyncMock(return_value=[])
        self.ops.fixture = False  # official-shape parsing lives in the production branch
        status = await self.ops._network_status()
        eth0, eth1 = status["interfaces"]
        self.assertEqual((eth0["ipv6_method"], eth0["ipv6_address"], eth0["ipv6_gateway"], eth0["ipv6_dns"]),
                         ("static", "fd00::10/64", "fd00::1", ["fd00::53"]))
        self.assertNotIn("ipv6_method", eth1)  # no official IPv6 block: rows are unchanged
        self.ops._supports = AsyncMock(return_value=True)
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            preview = await self.call("network.preview", interface="eth0", ipv6_method="auto")
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(Operations._rollback_ipv6(eth0), {"ipv6_method": "static", "ipv6_address": "fd00::10/64",
                                                           "ipv6_gateway": "fd00::1", "ipv6_dns": ["fd00::53"]})
        self.assertEqual(Operations._rollback_ipv6(eth1), {"ipv6_method": "auto"})
        self.ops._network_pending = {"token": "t", "deadline": time.monotonic() + 60, "interface": "eth0",
                                     "plan": {"interface": "eth0", "ipv6_method": "auto"}, "task": None}
        self.assertEqual(self.ops._network_readback(eth0, {"interface": "eth0", "ipv6_method": "auto"}), ["ipv6_method"])
        self.assertEqual(self.ops._network_readback(eth1, {"ipv6_method": "auto"}), ["ipv6_method"])
        self.assertEqual(self.ops._network_readback(eth0, {"interface": "eth0", "ipv6_method": "static",
                                                             "ipv6_address": "fd00::10/64", "ipv6_gateway": "fd00::1"}),
                         [])
        self.assertEqual(self.ops._network_readback(eth0, {"ipv6_method": "static", "ipv6_address": "fd00::9/64"}), ["ipv6_address"])
        self.ops.fixture = False  # confirm reads back through the production branch; Engine stays isolated
        self.ops._network_pending["plan"] = {"interface": "eth0", "ipv6_method": "auto"}
        official["interfaces"][0]["ipv6"] = {"method": "auto"}  # applied plan as the CLI now reports it
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            confirmed = await self.call("network.confirm", token="t", confirm=True)
        self.assertTrue(confirmed["ok"], confirmed)
        self.assertTrue(confirmed["readback_ok"], confirmed)
        self.ops._network_pending = {"token": "t2", "deadline": time.monotonic() + 60, "interface": "eth0",
                                     "plan": {"interface": "eth0", "ipv6_method": "disabled"}, "task": None}
        with patch("haos_manager.operations.os.geteuid", return_value=0):
            confirmed = await self.call("network.confirm", token="t2", confirm=True)
        self.assertTrue(confirmed["ok"], confirmed)
        self.assertFalse(confirmed["readback_ok"])
        self.assertEqual(confirmed["mismatches"], ["ipv6_method"])


if __name__ == "__main__":
    unittest.main()
