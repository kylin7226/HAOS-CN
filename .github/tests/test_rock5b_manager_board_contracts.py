"""Real-board CLI/sysfs shape contracts observed on Rock 5B."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
sys.path.insert(0, str(SOURCE))
from haos_manager.hardware import Hardware
from haos_manager.operations import Operations


OFFICIAL_NETWORK = {
    "interfaces": [{
        "interface": "enP4p65s0", "type": "ethernet", "enabled": True,
        "connected": True, "primary": True, "mac": "00:E0:4C:03:01:26",
        "ipv4": {"method": "auto", "address": ["192.168.199.229/24"],
                 "nameservers": ["192.168.199.1"], "gateway": "192.168.199.1"},
    }],
    "docker": {"interface": "hassio", "address": "172.30.32.0/16"},
}

OFFICIAL_OS = {
    "version": "18.5.dev513058401170001", "version_pending": None, "boot": "A",
    "boot_slots": {
        "A": {"state": "booted", "status": "good", "version": "18.5.dev513058401170001"},
        "B": {"state": "inactive", "status": "good", "version": "18.5.dev511013887570001"},
    },
}


class BoardShapeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="board-shape-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.ops = Operations(self.base / "prod", fixture=False)

    def test_pwm_fan_without_min_state_is_discovered_and_writable(self):
        thermal = self.base / "thermal"
        fan = thermal / "cooling_device0"
        fan.mkdir(parents=True)
        (fan / "type").write_text("pwm-fan\n")
        (fan / "cur_state").write_text("0\n")
        (fan / "max_state").write_text("6\n")
        hardware = Hardware(fixture=False)
        hardware.THERMAL_ROOT = thermal
        hardware.CPU_ROOT = self.base / "missing-cpufreq"
        hardware.DEVFREQ_ROOT = self.base / "missing-devfreq"
        entry = next(item for item in hardware.snapshot() if item["kind"] == "fan")
        self.assertEqual(entry["id"], "cooling_device0")
        self.assertEqual(entry["min_state"], 0)
        self.assertEqual(entry["max_state"], 6)
        self.assertEqual(entry["state"], 0)
        self.assertFalse(entry["readonly"])
        preview = hardware.preview("fan", {"level": 2})
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["revision"], hardware._fan_revision(entry))
        applied = hardware.apply("fan", {"level": 2}, preview["revision"])
        self.assertEqual(applied["state"], 2)
        self.assertEqual((fan / "cur_state").read_text().strip(), "2")
        with self.assertRaises(Exception):
            hardware.apply("fan", {"level": 1}, preview["revision"])

    async def test_network_status_preview_and_rollback_handle_official_shapes(self):
        self.ops._diagnostic_cli = AsyncMock(return_value=OFFICIAL_NETWORK)
        self.ops._network = AsyncMock(return_value=[])
        self.ops._supports = AsyncMock(return_value=True)
        status = await self.ops._network_status()
        self.assertTrue(status["official_available"])
        self.assertEqual(len(status["interfaces"]), 1)
        row = status["interfaces"][0]
        self.assertEqual(row["name"], "enP4p65s0")
        self.assertEqual(row["method"], "auto")
        self.assertEqual(row["address"], "192.168.199.229/24")
        self.assertEqual(row["gateway"], "192.168.199.1")
        with patch("os.geteuid", return_value=0):
            preview = await self.ops.dispatch("network.preview", {"interface": "enP4p65s0", "method": "auto"})
        self.assertTrue(preview["ok"], preview)
        self.assertFalse(preview["readonly"])
        self.assertEqual(preview["current"], row)
        rollback = self.ops._rollback_params("enP4p65s0", {
            "method": "static", "address": ["192.168.199.229/24"],
            "gateway": "192.168.199.1", "nameservers": ["192.168.199.1"]})
        self.assertEqual(rollback, {"interface": "enP4p65s0", "method": "static",
                                    "address": "192.168.199.229/24", "gateway": "192.168.199.1",
                                    "dns": ["192.168.199.1"]})

    async def test_os_info_accepts_dict_boot_slots(self):
        self.ops._cli_data = AsyncMock(return_value=OFFICIAL_OS)
        info = await self.ops._os_info()
        self.assertEqual(info["version"], "18.5.dev513058401170001")
        self.assertEqual({row["bootname"] for row in info["boot_slots"]}, {"A", "B"})
        self.assertEqual(next(row for row in info["boot_slots"] if row["bootname"] == "A")["version"],
                         "18.5.dev513058401170001")


if __name__ == "__main__":
    unittest.main()
