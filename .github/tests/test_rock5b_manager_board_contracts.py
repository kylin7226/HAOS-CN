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
from haos_manager.host import Rejected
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

    def test_pwm_fan_without_min_state_is_discovered_readonly(self):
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
        self.assertTrue(entry["readonly"])
        self.assertNotIn("persistent", entry)
        self.assertNotIn("写入", entry["reason"])
        with self.assertRaises(Rejected):
            hardware.preview("fan", {"level": 2})
        with self.assertRaises(Rejected):
            hardware.apply("fan", {"level": 2}, "unused")
        self.assertEqual((fan / "cur_state").read_text().strip(), "0")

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


class SerialParamsTests(unittest.TestCase):
    def _params(self, *, cmdline="", dropin=None, active=True, name="ttyS2", driver=True):
        from haos_manager import host as host_mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "proc").mkdir()
            (root / "proc" / "cmdline").write_text(cmdline, encoding="utf-8")
            if dropin:
                directory = root / "usr/lib/systemd/system" / f"serial-getty@{name}.service.d"
                directory.mkdir(parents=True)
                (directory / "1500000n8.conf").write_text(dropin, encoding="utf-8")
            if driver:
                target = root / "sys/devices/platform/feb50000.serial/tty" / name
                target.mkdir(parents=True)
                link = root / "sys/class/tty" / name / "device"
                link.parent.mkdir(parents=True)
                link.symlink_to(target)
            real_path = host_mod.Path

            def fake_path(value, *args, **kwargs):
                raw = str(value)
                return real_path(root / raw.lstrip("/") if raw.startswith("/") else value, *args, **kwargs)

            with patch.object(host_mod, "Path", side_effect=fake_path):
                return host_mod.Host._serial_params(name, active)

    def test_active_rescue_console_reports_baud_format_and_getty(self):
        result = self._params(
            cmdline="root=/dev/rauc0 console=ttyS2,1500000n8 quiet",
            dropin="[Service]\nExecStart=-/sbin/agetty -8 -o '-p -- \\u' 1500000 - $TERM\n",
        )
        self.assertEqual(result["baud"], 1500000)
        self.assertEqual(result["format"], "8N1")
        self.assertEqual(result["flow"], "无流控")
        self.assertEqual(result["summary"], "1500000 8N1 · 无流控")
        self.assertEqual(result["source"], "内核命令行 + getty 配置")
        self.assertEqual(result["cmdline"], "ttyS2,1500000n8")
        self.assertIn("agetty", result["dropin"])
        self.assertEqual(result["driver"], "feb50000.serial")

    def test_inactive_tty_only_reports_driver(self):
        result = self._params(cmdline="console=ttyS2,1500000n8", active=False, name="ttyS0")
        self.assertEqual(result["summary"], "未配置")
        self.assertIsNone(result["baud"])
        self.assertIsNone(result["cmdline"])
        self.assertEqual(result["driver"], "feb50000.serial")

    def test_cmdline_parity_and_flow_control(self):
        result = self._params(cmdline="console=ttyS2,115200e8r")
        self.assertEqual(result["baud"], 115200)
        self.assertEqual(result["format"], "8E1")
        self.assertEqual(result["flow"], "硬件流控")
        self.assertEqual(result["source"], "内核命令行")
        self.assertEqual(result["summary"], "115200 8E1 · 硬件流控")

    def test_dropin_ignores_getty_login_options_and_parses_7e1(self):
        plain = self._params(dropin="[Service]\nExecStart=-/sbin/agetty -8 -o '-p -- \\u' 1500000 - $TERM\n")
        self.assertEqual(plain["format"], "8N1")
        self.assertEqual(plain["baud"], 1500000)
        seven = self._params(dropin="[Service]\nExecStart=-/sbin/agetty -7 -e 9600 - $TERM\n")
        self.assertEqual(seven["format"], "7E1")
        self.assertEqual(seven["baud"], 9600)

    def test_dropin_ignores_commented_exec_start(self):
        result = self._params(dropin="[Service]\n#ExecStart=-/sbin/agetty -8 -o '-p -- \\u' 1500000 - $TERM\n")
        self.assertIsNone(result["dropin"])
        self.assertIsNone(result["baud"])
        self.assertEqual(result["summary"], "未配置")

    def test_missing_config_files_fall_back_to_unconfigured(self):
        result = self._params(driver=False)
        self.assertEqual(result["summary"], "未配置")
        self.assertEqual(result["format"], "8N1")
        self.assertEqual(result["flow"], "无流控")
        self.assertIsNone(result["source"])
        self.assertIsNone(result["driver"])


if __name__ == "__main__":
    unittest.main()
