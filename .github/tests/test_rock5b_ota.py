import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_rock5b import ROOT, run


OVERLAY = ROOT / "buildroot-external/board/radxa/rock5b/rootfs-overlay"
TOOL = OVERLAY / "usr/sbin/haos-rock5b-update"
LIBRARY = OVERLAY / "usr/lib/haos-rock5b-update"
BUNDLE = b"synthetic signed bundle fixture\x00\xff\n\x80"
MOCK = '''#!/usr/bin/python3
import json, os, pathlib, sys
base = pathlib.Path(os.environ["OTA_FIXTURE"])
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
with (base / "calls.jsonl").open("a") as output:
    output.write(json.dumps([name, *args]) + "\\n")
if name == "id":
    print("0")
elif name == "curl":
    assert args[0] == "-q"
    assert args[args.index("--proto") + 1] == "=https"
    assert args[args.index("--proto-redir") + 1] == "=https"
    if (base / "network-fail").exists():
        sys.exit(22)
    url = args[-1]
    assert url.startswith("https://api.github.com/repos/kylin7226/HAOS-CN/releases?") or url.startswith("https://github.com/kylin7226/HAOS-CN/releases/download/rock5b-")
    if "api.github.com" in url:
        page = url.rsplit("page=", 1)[1]
        source = base / ("page" + page + ".json")
    elif url.endswith("/rock5b-ota.json"):
        source = base / (url.split("/")[-2] + ".json")
    else:
        source = base / "bundle.raucb"
    pathlib.Path(args[args.index("--output") + 1]).write_bytes(source.read_bytes())
    if source.name == "bundle.raucb" and (base / "download-pending").exists():
        (base / "state/pending.json").write_text(json.dumps({"boot_id": "first-boot", "version": "18.5.0.1"}))
elif name == "busctl":
    print('s "busy"' if (base / "busy").exists() else 's "idle"')
elif name == "fw_printenv":
    assert args in (["-n", "BOOT_A_LEFT"], ["-n", "BOOT_B_LEFT"])
    if (base / "env-fail").exists():
        sys.exit(1)
    path = base / "attempts"
    print(path.read_text().strip() if path.exists() else "3")
elif name == "rauc":
    if "status" in args:
        print((base / "slots.json").read_text())
    elif "info" in args:
        assert any(arg.startswith("--keyring=") for arg in args)
        if (base / "untrusted").exists():
            sys.exit(1)
        print((base / "manifest.json").read_text())
    elif "install" in args:
        if (base / "install-fail").exists():
            sys.exit(1)
        (base / "installed").write_text(args[-1])
    else:
        sys.exit(1)
else:
    sys.exit(1)
'''


def release(upstream="18.5", revision=1):
    components = upstream.split(".")
    version = ".".join(components + (["0"] if len(components) == 2 else []) + [str(revision)])
    tag = f"rock5b-{upstream}-r{revision}"
    names = [f"haos_rock5b-{version}.img.xz", f"haos_rock5b-{version}.raucb",
             "SHA256SUMS.rock5b", "build-info.txt", "rock5b-ota.json"]
    entry = {"tag_name": tag, "draft": False, "prerelease": False,
             "assets": [{"name": name, "state": "uploaded", "size": len(BUNDLE)} for name in names]}
    index = {"schema": 1, "channel": "stable", "board": "rock5b", "compatible": "haos-rock5b",
             "version": version, "upstream_ref": upstream, "revision": revision, "release_tag": tag,
             "minimum_version": "18.5", "source_major": int(components[0]),
             "bundle": {"name": names[1], "size": len(BUNDLE), "sha256": hashlib.sha256(BUNDLE).hexdigest()}}
    return entry, index


class HostOtaFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rock5b-ota-TEST-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for name in ("id", "curl", "rauc", "busctl", "fw_printenv", "reboot", "systemctl", "ha"):
            path = self.bin / name
            path.write_text(MOCK)
            path.chmod(0o755)
        self.tool = self.base / "haos-rock5b-update"
        source = TOOL.read_text()
        replacements = {"os_release=/usr/lib/os-release": f"os_release={self.base}/os-release",
                        "library=/usr/lib/haos-rock5b-update": f"library={LIBRARY}",
                        "state=/mnt/data/rock5b-update": f"state={self.base}/state",
                        "lock=/run/supervisor/rock5b-update.lock": f"lock={self.base}/lock",
                        "keyring=/etc/rauc/keyring.pem": f"keyring={self.base}/TEST-keyring.pem",
                        "boot_id=/proc/sys/kernel/random/boot_id": f"boot_id={self.base}/boot-id"}
        for old, new in replacements.items():
            self.assertIn(old, source)
            source = source.replace(old, new)
        self.tool.write_text(source)
        self.current("18.5")
        (self.base / "boot-id").write_text("first-boot\n")
        (self.base / "TEST-keyring.pem").write_text("synthetic public TEST keyring\n")
        (self.base / "bundle.raucb").write_bytes(BUNDLE)
        self.slots = {"compatible": "haos-rock5b", "boot_primary": "kernel.0", "booted": "A",
                      "slots": [{"kernel.0": {"class": "kernel", "state": "booted", "boot_status": "good", "bootname": "A"}},
                                {"kernel.1": {"class": "kernel", "state": "inactive", "boot_status": "good", "bootname": "B"}}]}
        self.write("slots.json", self.slots)
        self.write("manifest.json", {"compatible": "haos-rock5b", "version": "18.5.0.1", "format": "verity"})
        self.entries = []
        self.add_release()
        self.env = dict(PATH=f"{self.bin}:/usr/bin:/bin", LC_ALL="C", OTA_FIXTURE=str(self.base))

    def write(self, name, value):
        (self.base / name).write_text(json.dumps(value))

    def current(self, version, board="rock5b"):
        (self.base / "os-release").write_text(f'ID=haos\nVARIANT_ID={board}\nVERSION_ID="{version}"\n')

    def add_release(self, upstream="18.5", revision=1):
        entry, index = release(upstream, revision)
        self.entries.append(entry)
        self.write("page1.json", self.entries)
        self.write(f"{entry['tag_name']}.json", index)
        return entry, index

    def invoke(self, *args, answer=""):
        return run("sh", str(self.tool), *args, input=answer, env=self.env)

    def invoke_bytes(self, *args):
        return subprocess.run(["sh", str(self.tool), *args], input=b"", capture_output=True, env=self.env)

    def calls(self):
        path = self.base / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def status(self):
        return json.loads((self.base / "state/status.json").read_text())


class HostOtaTests(HostOtaFixture):
    def test_check_and_status_never_install_or_reboot(self):
        result = self.invoke("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.status()["candidate"]["version"], "18.5.0.1")
        calls = self.calls()
        self.assertFalse(any(call[0] == "rauc" for call in calls))
        result = self.invoke("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["current_version"], "18.5")
        self.assertFalse(any(call[0] == "curl" for call in self.calls()[len(calls):]))
        self.assertEqual(list((self.base / "state").glob("work.*")), [])

    def test_numeric_selection_ignores_publication_order_and_other_channels(self):
        self.add_release(revision=9)
        self.add_release(revision=10)
        self.add_release("18.5.1")
        self.add_release("18.6")
        other, _ = release("19.0")
        self.entries.extend([other, dict(other, tag_name="rock5b-dev"),
                             dict(other, tag_name="v2026.12.08-rock5b.1.1")])
        self.write("page1.json", list(reversed(self.entries)))
        result = self.invoke("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.status()["candidate"]["version"], "18.6.0.1")

    def test_old_dev_version_can_migrate_but_no_downgrade(self):
        self.current("18.5.dev1230001")
        self.assertEqual(self.invoke("check").returncode, 0)
        self.assertEqual(self.status()["candidate"]["version"], "18.5.0.1")
        self.current("18.5.0.1")
        self.assertEqual(self.invoke("check").returncode, 0)
        self.assertIsNone(self.status()["candidate"])
        result = self.invoke("install", "18.5.0.1", answer="18.5.0.1\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.base / "installed").exists())

    def test_index_version_board_path_and_hash_validation(self):
        _, original = release()
        cases = [{"version": "18.5.0.2"}, {"board": "green"}, {"channel": "dev"},
                 {"source_major": 19}, {"minimum_version": "bad"}, {"revision": 2},
                 {"release_tag": "rock5b-dev"},
                 {"bundle": dict(original["bundle"], name="../../unsafe.raucb")},
                 {"bundle": dict(original["bundle"], sha256="bad")},
                 {"bundle": dict(original["bundle"], size=1)}]
        for change in cases:
            with self.subTest(change=change):
                self.write("rock5b-18.5-r1.json", dict(original, **change))
                result = self.invoke("check")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse((self.base / "installed").exists())

    def test_incomplete_draft_prerelease_and_legacy_assets_are_not_candidates(self):
        entry, _ = release()
        self.write("page1.json", [dict(entry, assets=entry["assets"][:-1]), dict(entry, draft=True),
                                  dict(entry, prerelease=True), dict(entry, tag_name="rock5b-18.5")])
        result = self.invoke("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(self.status()["candidate"])

    def test_unsupported_minimum_and_wrong_host_are_rejected(self):
        self.current("18.4")
        self.assertEqual(self.invoke("check").returncode, 0)
        self.assertIsNone(self.status()["candidate"])
        self.current("18.5", "green")
        count = len(self.calls())
        self.assertNotEqual(self.invoke("check").returncode, 0)
        self.assertFalse(any(call[0] == "curl" for call in self.calls()[count:]))

    def test_install_requires_explicit_confirmation_and_never_reboots(self):
        result = self.invoke("install", "18.5.0.1", answer="no\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.base / "installed").exists())
        result = self.invoke("install", "18.5.0.1", answer="18.5.0.1\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.base / "installed").exists())
        self.assertFalse(any(call[0] in ("reboot", "systemctl", "ha") for call in self.calls()))
        self.assertEqual(list((self.base / "state").glob("work.*")), [])
        self.assertEqual(self.invoke("check").returncode, 0)
        info = json.loads(self.invoke("status").stdout)
        self.assertEqual(info["reboot_pending_version"], "18.5.0.1")
        self.assertNotEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)

    def test_bad_checksum_untrusted_or_wrong_signed_manifest_prevent_install(self):
        _, index = release()
        self.write("rock5b-18.5-r1.json", dict(index, bundle=dict(index["bundle"], sha256="0" * 64)))
        self.assertNotEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        self.write("rock5b-18.5-r1.json", index)
        (self.base / "untrusted").touch()
        self.assertNotEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        (self.base / "untrusted").unlink()
        for manifest in ({"compatible": "haos-green", "version": "18.5.0.1", "format": "verity"},
                         {"compatible": "haos-rock5b", "version": "18.5.0.2", "format": "verity"},
                         {"compatible": "haos-rock5b", "version": "18.5.0.1", "format": "plain"}):
            self.write("manifest.json", manifest)
            self.assertNotEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        self.assertFalse((self.base / "installed").exists())

    def test_busy_unhealthy_pending_or_failed_rauc_never_reports_success(self):
        (self.base / "busy").touch()
        self.assertNotEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        (self.base / "busy").unlink()
        for change in ({"boot_primary": "kernel.1"}, {"compatible": "haos-green"},
                       {"slots": [{"kernel.0": {"class": "kernel", "state": "booted", "boot_status": "bad"}}]}):
            self.write("slots.json", dict(self.slots, **change))
            self.assertNotEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        self.write("slots.json", self.slots)
        (self.base / "install-fail").touch()
        result = self.invoke("install", "18.5.0.1", answer="18.5.0.1\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("installed. Reboot", result.stdout)
        self.assertFalse((self.base / "state/pending.json").exists())

    def test_trial_boot_good_without_mark_good_cannot_overwrite_rollback_slot(self):
        for attempts in ("2", "1", "0", "invalid", ""):
            with self.subTest(attempts=attempts):
                (self.base / "attempts").write_text(attempts)
                result = self.invoke("install", "18.5.0.1", answer="18.5.0.1\n")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("has not completed mark-good", result.stderr)
                self.assertFalse((self.base / "installed").exists())
        (self.base / "attempts").write_text("3")
        (self.base / "env-fail").touch()
        self.assertNotEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        self.assertFalse((self.base / "installed").exists())
        (self.base / "env-fail").unlink()
        self.assertEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)

    def test_boot_slot_b_uses_its_own_confirmation_counter(self):
        self.slots["boot_primary"] = "kernel.1"
        self.slots["booted"] = "B"
        self.slots["slots"][0]["kernel.0"]["state"] = "inactive"
        self.slots["slots"][1]["kernel.1"]["state"] = "booted"
        self.write("slots.json", self.slots)
        self.assertEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        calls = [call for call in self.calls() if call[0] == "fw_printenv"]
        self.assertEqual(calls, [["fw_printenv", "-n", "BOOT_B_LEFT"]] * 2)

    def test_network_failure_preserves_last_successful_check_and_lock_excludes_writers(self):
        self.assertEqual(self.invoke("check").returncode, 0)
        original = self.status()
        (self.base / "network-fail").touch()
        self.assertNotEqual(self.invoke("check").returncode, 0)
        self.assertEqual(self.status(), original)
        (self.base / "network-fail").unlink()
        import fcntl
        with (self.base / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertNotEqual(self.invoke("check").returncode, 0)
        self.assertEqual(list((self.base / "state").glob("work.*")), [])

    def test_release_pagination(self):
        entry, _ = release()
        self.write("page1.json", [dict(entry, tag_name=f"vhistory-{i}") for i in range(100)])
        self.write("page2.json", [entry])
        result = self.invoke("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.status()["candidate"]["version"], "18.5.0.1")

    def test_publisher_index_is_consumed_by_host_tool(self):
        images = self.base / "images"
        images.mkdir()
        for name in ("haos_rock5b-18.5.0.1.img.xz", "haos_rock5b-18.5.0.1.raucb", "build-info.txt"):
            (images / name).write_bytes(BUNDLE)
        result = run("python3", str(ROOT / ".github/scripts/prepare-rock5b-release.py"),
                     str(images), "haos_rock5b-18.5.0.1", "1", "1", "--upstream-ref", "18.5",
                     "--revision", "1", "--minimum-version", "18.5")
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.base / "rock5b-18.5-r1.json").write_bytes((images / "rock5b-ota.json").read_bytes())
        result = self.invoke("install", "18.5.0.1", answer="18.5.0.1\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.base / "installed").exists())

    def test_invalid_current_version_is_not_a_successful_check(self):
        for version in ("unknown", "18.5.post1", "65536.0", "18.05", "18.5.0.1;exit 0"):
            with self.subTest(version=version):
                self.current(version)
                self.assertNotEqual(self.invoke("check").returncode, 0)
        self.assertFalse((self.base / "state/status.json").exists())

    def test_changed_boot_clears_reboot_pending_display(self):
        self.assertEqual(self.invoke("install", "18.5.0.1", answer="18.5.0.1\n").returncode, 0)
        (self.base / "boot-id").write_text("second-boot\n")
        self.current("18.5.0.1")
        self.assertEqual(self.invoke("check").returncode, 0)
        self.assertIsNone(json.loads(self.invoke("status").stdout)["reboot_pending_version"])
        self.assertIsNone(self.status()["candidate"])

    def test_prepare_returns_only_original_binary_without_install_or_prompt(self):
        result = self.invoke_bytes("prepare", "18.5.0.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, BUNDLE)
        self.assertFalse((self.base / "installed").exists())
        self.assertFalse((self.base / "state/pending.json").exists())
        self.assertFalse(any(call[0] in ("reboot", "systemctl", "ha") or
                             (call[0] == "rauc" and "install" in call) for call in self.calls()))
        calls = self.calls()
        gates = [i for i, call in enumerate(calls) if call[0] == "busctl"]
        downloads = [i for i, call in enumerate(calls) if call[0] == "curl"]
        self.assertEqual(len(gates), 2)
        self.assertLess(gates[0], downloads[0])
        self.assertGreater(gates[1], downloads[-1])
        self.assertEqual(list((self.base / "state").glob("work.*")), [])

    def test_prepare_validation_failures_emit_no_bundle_bytes(self):
        _, original = release()
        manifest = {"compatible": "haos-rock5b", "version": "18.5.0.1", "format": "verity"}
        for case in ("hash", "untrusted", "board", "version", "format", "missing",
                     "short", "pending", "download-pending", "malformed-pending", "network"):
            with self.subTest(case=case):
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
                elif case in ("board", "version", "format"):
                    key, value = {"board": ("compatible", "haos-green"), "version": ("version", "18.5.0.2"),
                                  "format": ("format", "plain")}[case]
                    self.write("manifest.json", dict(manifest, **{key: value}))
                elif case == "missing":
                    self.write("page1.json", [])
                elif case == "short":
                    (self.base / "bundle.raucb").write_bytes(BUNDLE[:-1])
                elif case in ("pending", "malformed-pending"):
                    (self.base / "state").mkdir(exist_ok=True)
                    self.write("state/pending.json", {"boot_id": "first-boot", "version": "18.5.0.1"})
                    if case == "malformed-pending":
                        (self.base / "state/pending.json").write_text("invalid")
                else:
                    (self.base / ("network-fail" if case == "network" else case)).touch()
                result = self.invoke_bytes("prepare", "18.5.0.1")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")
                self.assertFalse((self.base / "installed").exists())
                self.assertEqual(list((self.base / "state").glob("work.*")), [])

    def test_prepare_requires_strict_newer_supported_version(self):
        for version in ("", "18.5", "18.5.0.0", "18.05.0.1", "18.5.0.65536", "65536.5.0.1", "18.5.0.1;id"):
            with self.subTest(version=version):
                count = len(self.calls())
                result = self.invoke_bytes("prepare", version)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")
                self.assertFalse(any(call[0] == "curl" for call in self.calls()[count:]))
        for current, requested in (("18.5.0.1", "18.5.0.1"), ("18.6", "18.5.0.1"),
                                   ("18.4", "18.5.0.1"), ("18.5", "19.0.0.1")):
            with self.subTest(current=current, requested=requested):
                self.current(current)
                self.add_release("19.0")
                result = self.invoke_bytes("prepare", requested)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")

    def test_ready_only_gates_and_helpers_do_not_relock_runtime_lock(self):
        import fcntl
        with (self.base / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (self.base / "network-fail").touch()
            result = self.invoke_bytes("ready")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, b"")
            self.assertFalse(any(call[0] == "curl" for call in self.calls()))
            (self.base / "network-fail").unlink()
            self.assertNotEqual(self.invoke("check").returncode, 0)
            self.assertNotEqual(self.invoke("install", "18.5.0.1").returncode, 0)
            result = self.invoke_bytes("prepare", "18.5.0.1")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, BUNDLE)
        count = len(self.calls())
        for name in ("busy", "env-fail"):
            (self.base / name).touch()
            self.assertNotEqual(self.invoke_bytes("ready").returncode, 0)
            (self.base / name).unlink()
        self.write("slots.json", dict(self.slots, compatible="haos-green"))
        self.assertNotEqual(self.invoke_bytes("ready").returncode, 0)
        self.write("slots.json", self.slots)
        (self.base / "attempts").write_text("2")
        self.assertNotEqual(self.invoke_bytes("ready").returncode, 0)
        (self.base / "attempts").write_text("3")
        self.write("state/pending.json", {"boot_id": "first-boot", "version": "18.5.0.1"})
        self.assertNotEqual(self.invoke_bytes("ready").returncode, 0)
        self.assertFalse(any(call[0] == "curl" for call in self.calls()[count:]))
        self.assertFalse((self.base / "installed").exists())

    def test_runtime_packaging_and_timer_only_check(self):
        config = (ROOT / "buildroot-external/configs/rock5b_defconfig").read_text()
        for option in ("BR2_PACKAGE_RAUC_JSON=y", "BR2_PACKAGE_UTIL_LINUX_BINARIES=y", "BR2_PACKAGE_JQ=y", "BR2_PACKAGE_ONIGURUMA=y", "BR2_PACKAGE_LIBCURL_CURL=y"):
            self.assertIn(option, config)
        self.assertIn("/board/radxa/rock5b/rootfs-overlay", config)
        unit = OVERLAY / "usr/lib/systemd/system"
        self.assertEqual(os.readlink(unit / "timers.target.wants/haos-rock5b-update.timer"), "../haos-rock5b-update.timer")
        self.assertTrue(TOOL.stat().st_mode & 0o111)
        service = (unit / "haos-rock5b-update.service").read_text()
        self.assertIn("ExecStart=/usr/sbin/haos-rock5b-update check", service)
        self.assertIn("RequiresMountsFor=/mnt/data", service)
        self.assertNotIn("supervisor", service.lower())
        self.assertEqual(run("sh", "-n", str(TOOL)).returncode, 0)


if __name__ == "__main__":
    unittest.main()
