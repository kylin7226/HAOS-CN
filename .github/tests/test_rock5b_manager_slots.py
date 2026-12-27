"""Isolated A/B boot slot status and one-click switch/reboot contract tests."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
ASSETS = ROOT / "buildroot-external/package/haos-rock5b-manager/assets"
sys.path.insert(0, str(SOURCE))
from haos_manager.broker import OPERATIONS
from haos_manager.host import Rejected
from haos_manager.operations import Operations


RAUC_STATUS = {
    "compatible": "haos-rock5b",
    "booted": "kernel.1 (B)",
    "boot_primary": "kernel.1",
    "boot_status": "good",
    "slots": [
        {"kernel.0": {"class": "kernel", "state": "inactive", "boot_status": "good",
                      "bootname": "A", "device": "/dev/mmcblk0p4"}},
        {"kernel.1": {"class": "kernel", "state": "booted", "boot_status": "good",
                      "bootname": "B", "device": "/dev/mmcblk0p5"}},
        {"rootfs.0": {"class": "rootfs", "state": "inactive", "boot_status": "good",
                      "bootname": "A", "device": "/dev/mmcblk0p6"}},
        {"rootfs.1": {"class": "rootfs", "state": "booted", "boot_status": "good",
                      "bootname": "B", "device": "/dev/mmcblk0p7"}},
    ],
}


class SlotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="haos-slots-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.ops = Operations(self.base / "prod", fixture=False)
        self.commands = []
        self.ota_ready_ok = True
        self.booted = "A"
        self.order = "A B"
        self.attempts = {"A": 3, "B": 3}
        self.readback = None

        async def run(argv, timeout=15):
            self.commands.append(list(argv))
            if argv[:2] == ["/usr/bin/rauc", "status"]:
                status = dict(RAUC_STATUS)
                if self.booted == "A":
                    status.update(booted="kernel.0 (A)", boot_primary="kernel.0")
                booted_kernel = "kernel.0" if self.booted == "A" else "kernel.1"
                status["slots"] = [
                    {name: {**info, "state": "booted" if name == booted_kernel else "inactive"}}
                    for item in RAUC_STATUS["slots"] for name, info in item.items()
                ]
                return json.dumps(status)
            if argv[0] in ("/usr/sbin/fw_printenv", "/usr/bin/fw_printenv"):
                name = argv[-1]
                return {"BOOT_ORDER": self.order,
                        "BOOT_A_LEFT": str(self.attempts["A"]),
                        "BOOT_B_LEFT": str(self.attempts["B"])}[name] + "\n"
            if argv[0] in ("/usr/sbin/fw_setenv", "/usr/bin/fw_setenv"):
                if argv[1] == "BOOT_ORDER":
                    self.order = argv[2]
                return ""
            if argv[:3] == ["/usr/bin/ha", "host", "reboot"]:
                return json.dumps({"result": "ok", "data": {}})
            raise Rejected(f"unexpected command: {argv}")

        async def ota_run(argv, timeout=15):
            self.commands.append(list(argv))
            if not self.ota_ready_ok:
                raise Rejected("ready guard failed")
            return ""

        self.ops.runner.run = run
        self.ops.ota_runner.run = ota_run
        self.patches = [
            patch.object(Operations, "_fw_tool", side_effect=lambda kind:
                         "/usr/sbin/fw_printenv" if kind == "get" else "/usr/sbin/fw_setenv"),
            patch("haos_manager.operations.os.geteuid", return_value=0),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    async def test_slot_parses_rauc_status_booted_variants(self):
        self.assertEqual(await self.ops._slot(), "A")
        self.booted = "B"
        self.assertEqual(await self.ops._slot(), "B")
        self.ops.runner.run = lambda argv, timeout=15: asyncio.sleep(0, result=json.dumps({"booted": "unknown"}))
        self.assertIsNone(await self.ops._slot())

    async def test_fixture_status_and_switch_never_touch_host(self):
        ops = Operations(self.base / "never-created", fixture=True)
        with patch("asyncio.create_subprocess_exec", side_effect=AssertionError("host execution")):
            status = await ops.dispatch("slots.status", {})
            self.assertTrue(status["fixture"])
            self.assertEqual(status["status"]["booted"], "A")
            self.assertFalse(status["switch_ready"])
            switched = await ops.dispatch("slots.switch", {"slot": "B", "confirm": True})
            self.assertTrue(switched["fixture"])
            self.assertFalse(switched["automatic_reboot"])
        self.assertEqual(list(self.base.iterdir()), [])

    async def test_slots_status_reports_booted_slot_uboot_attempts_and_guard(self):
        self.booted = "B"
        self.order = "B A"
        self.attempts = {"A": 3, "B": 2}
        result = await self.ops.dispatch("slots.status", {})
        self.assertTrue(result["ok"])
        self.assertFalse(result["fixture"])
        self.assertEqual(result["status"]["booted"], "B")
        self.assertEqual(result["status"]["booted_raw"], "kernel.1 (B)")
        self.assertEqual([s["bootname"] for s in result["status"]["slots"]], ["A", "B", "A", "B"])
        self.assertEqual(result["uboot"]["order"], "B A")
        self.assertEqual(result["uboot"]["attempts"], {"A": 3, "B": 2})
        self.assertFalse(result["uboot"]["marked_good"])
        self.assertTrue(result["switch_ready"])
        self.assertIn("/usr/sbin/haos-rock5b-update", [c[0] for c in self.commands])

    async def test_switch_writes_boot_order_reads_back_and_reboots(self):
        result = await self.ops.dispatch("slots.switch", {"slot": "B", "confirm": True})
        self.assertTrue(result["ok"])
        self.assertEqual(result["from"], "A")
        self.assertEqual(result["slot"], "B")
        self.assertEqual(result["order"], "B A")
        self.assertTrue(result["automatic_reboot"])
        self.assertEqual(result["status"], "accepted")
        self.assertIn(["/usr/sbin/fw_setenv", "BOOT_ORDER", "B A"], self.commands)
        self.assertIn(["/usr/bin/ha", "host", "reboot", "--no-progress", "--raw-json"], self.commands)
        self.assertEqual(self.commands.count(["/usr/sbin/fw_setenv", "BOOT_ORDER", "B A"]), 1)

    async def test_switch_rejects_invalid_unconfirmed_and_unsafe_states(self):
        cases = [
            ({"slot": "B"}, "invalid fields"),
            ({"slot": "C", "confirm": True}, "invalid value"),
            ({"slot": "A", "confirm": True}, "无需切换"),
        ]
        for params, expected in cases:
            with self.subTest(params=params):
                result = await self.ops.dispatch("slots.switch", params)
                self.assertFalse(result["ok"])
                self.assertIn(expected, result["reason"])
        self.ota_ready_ok = False
        result = await self.ops.dispatch("slots.switch", {"slot": "B", "confirm": True})
        self.assertTrue(result["readonly"])
        self.ota_ready_ok = True
        self.attempts["B"] = 0
        result = await self.ops.dispatch("slots.switch", {"slot": "B", "confirm": True})
        self.assertTrue(result["readonly"])
        self.assertIn("次数", result["reason"])
        self.attempts["B"] = 3
        with patch("haos_manager.operations.os.geteuid", return_value=1000):
            result = await self.ops.dispatch("slots.switch", {"slot": "B", "confirm": True})
        self.assertTrue(result["readonly"])
        self.assertFalse(any(c[0].endswith("fw_setenv") for c in self.commands))
        self.assertFalse(any(c[:3] == ["/usr/bin/ha", "host", "reboot"] for c in self.commands))

    async def test_switch_readback_mismatch_does_not_reboot(self):
        original = self.ops.runner.run

        async def bad_readback(argv, timeout=15):
            self.commands.append(list(argv))
            if argv[0] in ("/usr/sbin/fw_printenv", "/usr/bin/fw_printenv") and argv[-1] == "BOOT_ORDER":
                return "A B\n"
            return await original(argv, timeout=timeout)

        self.ops.runner.run = bad_readback
        result = await self.ops.dispatch("slots.switch", {"slot": "B", "confirm": True})
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(any(c[:3] == ["/usr/bin/ha", "host", "reboot"] for c in self.commands))
        self.ops.runner.run = original

    def test_broker_and_frontend_contracts_register_slot_operations(self):
        self.assertIn("slots.status", OPERATIONS)
        self.assertIn("slots.switch", OPERATIONS)
        self.assertIn("slots.switch", Operations.MUTATIONS)
        app = (ASSETS / "app.js").read_text(encoding="utf-8")
        self.assertIn("'slots.status'", app)
        self.assertIn("'slots.switch'", app)
        self.assertIn("function slotsPanel()", app)
        self.assertIn("slotsPanel(), hostPowerPanel()", app)


if __name__ == "__main__":
    unittest.main()
