import asyncio
import copy
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
ASSETS = ROOT / "buildroot-external/package/haos-rock5b-manager/assets"
sys.path.insert(0, str(SOURCE))
from haos_manager.auth import password_record
from haos_manager.host import Rejected
from haos_manager.ssh import FIXTURE_KEY, FIXTURE_SECOND_KEY
from haos_manager.ssh_keys import parse_public_key
from haos_manager.ssh_live import DEFAULT_PORT, JOURNALCTL, SYSTEMCTL, LiveSSH

TWEETNACL_VERSION = "1.0.3"
TWEETNACL_URL = f"https://registry.npmjs.org/tweetnacl/-/tweetnacl-{TWEETNACL_VERSION}.tgz"
TWEETNACL_SHA256 = "5f8dc49cb4483e206ba3ebb22abbccfc0218c59b60fc78cce24197ced5b9e102"
NACL_FAST_MIN_SHA256 = "3ec535c004aeeb225785d8e93fb33bf99f52e399bd7dfc01969b5629baea5131"


def tweetnacl_bundle(directory):
    """The pinned browser bundle, from a local copy or the hash-verified npm tarball."""
    for candidate in (os.environ.get("HAOS_TWEETNACL_JS"),):
        if candidate and Path(candidate).is_file():
            path = Path(candidate)
            if hashlib.sha256(path.read_bytes()).hexdigest() != NACL_FAST_MIN_SHA256:
                raise ValueError(f"tweetnacl 浏览器包摘要不符: {path}")
            return path
    try:
        data = urlopen(TWEETNACL_URL, timeout=60).read()
    except OSError as exc:
        raise unittest.SkipTest(f"离线环境无法获取 tweetnacl {TWEETNACL_VERSION}: {exc}") from exc
    if hashlib.sha256(data).hexdigest() != TWEETNACL_SHA256:
        raise ValueError("tweetnacl 压缩包摘要不符")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        bundle = archive.extractfile("package/nacl-fast.min.js").read()
    if hashlib.sha256(bundle).hexdigest() != NACL_FAST_MIN_SHA256:
        raise ValueError("tweetnacl 浏览器包摘要不符")
    path = Path(directory) / "nacl-fast.min.js"
    path.write_bytes(bundle)
    return path


class MemoryStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.fixture = False
        self.memory = {}

    def read(self, name, default=None):
        return copy.deepcopy(self.memory.get(name, default))

    def _check(self):
        return None

    def write(self, name, value):
        self.memory[name] = copy.deepcopy(value)

    def remove(self, name):
        self.memory.pop(name, None)


class LiveSSHTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="haos-live-ssh-")
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.authorized_keys = base / "authorized_keys"
        self.boot_config = base / "boot" / "CONFIG"
        self.usb_link = base / "by-label" / "CONFIG"
        self.usb_mount = base / "mnt-config"
        self.usb_link.parent.mkdir()
        self.boot_id_path = base / "boot_id"
        self.boot_id_path.write_text("boot-test-1234")
        self.store = MemoryStore(base / "private")
        self.store.directory.mkdir()
        self.now = 1000.0
        self.wall = 1_800_000_000.0
        self.active = False
        self.commands = []
        self.journal = ""
        self.chowns = []
        self.ssh = LiveSSH(self.store, clock=lambda: self.now,
                           authorized_keys=self.authorized_keys, boot_config=self.boot_config,
                           usb_link=self.usb_link, usb_mount=self.usb_mount,
                           boot_id_path=self.boot_id_path, disabled_marker=base / "etc/ssh-disabled")
        real_fstat = os.fstat

        def root_fstat(fd):
            info = real_fstat(fd)
            return os.stat_result((info.st_mode, info.st_ino, info.st_dev, info.st_nlink, 0, 0,
                                   info.st_size, info.st_atime, info.st_mtime, info.st_ctime))

        self.patches = [
            patch("haos_manager.ssh_live._run", side_effect=self.fake_run),
            patch("haos_manager.ssh_live._listen_ports", side_effect=lambda: [DEFAULT_PORT] if self.active else []),
            patch("haos_manager.ssh_live.os.chown", side_effect=lambda path, uid, gid: self.chowns.append((Path(path), uid, gid))),
            patch("haos_manager.ssh_live.os.fstat", side_effect=root_fstat),
            patch("haos_manager.ssh_live.time.time", side_effect=lambda: self.wall),
            patch("haos_manager.auth.os.geteuid", return_value=0),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.old_key = parse_public_key(FIXTURE_KEY)["fingerprint"]
        self.new_key = parse_public_key(FIXTURE_SECOND_KEY)["fingerprint"]

    def fake_run(self, argv, timeout=10):
        self.commands.append(argv)
        if argv[0] == JOURNALCTL:
            return self.journal
        if argv[:2] == [SYSTEMCTL, "is-active"] and argv[2] == "dropbear.service":
            return "active\n" if self.active else "inactive\n"
        if argv[:2] == [SYSTEMCTL, "start"] and argv[2] == "dropbear.service":
            self.active = True
            return ""
        if argv[:2] == [SYSTEMCTL, "stop"] and argv[2] == "dropbear.service":
            self.active = False
            return ""
        raise AssertionError(f"unexpected command: {argv}")

    def seed_host_key(self, line=FIXTURE_KEY, active=True):
        self.authorized_keys.write_text(line.strip() + "\n", encoding="utf-8")
        self.authorized_keys.chmod(0o600)
        self.active = active

    def journal_line(self, fingerprint, client_ip="192.0.2.10", client_port=44444, offset=0):
        stamp = datetime.fromtimestamp(self.wall + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
        return f"{stamp} host dropbear[123]: Pubkey auth succeeded for 'root' with ssh-ed25519 key {fingerprint} from {client_ip}:{client_port}"

    def apply(self, changes):
        preview = self.ssh.preview(changes)
        self.assertTrue(preview["ok"])
        self.assertFalse(preview["fixture"])
        self.assertEqual(preview["expires_in"], 120)
        result = self.ssh.apply(preview["preview_token"], True)
        self.assertEqual(result["status"], "awaiting_confirmation")
        return result

    def confirm_ssh(self, result, fingerprint, client_ip="192.0.2.10", client_port=44444,
                    journal_port=None, offset=0):
        self.now += 1
        self.wall += 1
        self.journal = self.journal_line(fingerprint, client_ip, journal_port or client_port, offset) + "\n"
        connection = f"{client_ip} {client_port} 192.0.2.2 {DEFAULT_PORT}"
        return self.ssh.confirm_from_ssh(result["transaction"]["id"], result["confirmation_code"], connection)

    def test_snapshot_reports_production_paths_and_fixed_port(self):
        snap = self.ssh.snapshot()
        self.assertFalse(snap["fixture"])
        self.assertTrue(snap["supported"])
        self.assertFalse(snap["readonly"])
        self.assertEqual(snap["status"], "inactive")
        self.assertEqual(snap["port"], DEFAULT_PORT)
        self.assertEqual(snap["listening_ports"], [])
        self.assertEqual(snap["configured"], {"enabled": False, "port": DEFAULT_PORT})
        self.assertEqual([item["id"] for item in snap["sources"]], ["boot-config", "usb-config"])
        self.assertTrue(all(not item["present"] and item["readable"] for item in snap["sources"]))

    def test_config_source_conflict_blocks_preview_and_marks_readonly(self):
        self.boot_config.mkdir(parents=True)
        (self.boot_config / "authorized_keys").write_text(FIXTURE_KEY + "\n")
        snap = self.ssh.snapshot()
        self.assertFalse(snap["supported"])
        self.assertTrue(snap["readonly"])
        self.assertIn("CONFIG", snap["reason"])
        with self.assertRaises(Rejected):
            self.ssh.preview({"add_keys": [FIXTURE_SECOND_KEY]})

    def test_port_change_and_custom_port_are_rejected(self):
        self.seed_host_key()
        for changes in ({"port": 22223}, {"port": 22222}, {"enabled": True, "port": 22223}):
            with self.subTest(changes=changes), self.assertRaises(Rejected):
                self.ssh.preview(changes)

    def test_apply_writes_atomic_0600_keys_and_requires_journal_proof_from_new_connection(self):
        self.seed_host_key()
        result = self.apply({"add_keys": [FIXTURE_SECOND_KEY]})
        self.assertEqual(result["transaction"]["phase"], "trial")
        self.assertEqual((result["step"], result["steps"]), (1, 1))
        self.assertEqual((result["transaction"]["step"], result["transaction"]["steps"]), (1, 1))
        self.assertEqual(len(result["confirmation_code"]), 32)
        self.assertIn("haos-manager ssh-confirm", result["reason"])
        self.assertEqual(self.authorized_keys.stat().st_mode & 0o777, 0o600)
        self.assertTrue(all(uid == 0 and gid == 0 for _, uid, gid in self.chowns))
        self.assertEqual([parse_public_key(line)["fingerprint"] for line in self.authorized_keys.read_text().splitlines()],
                         [self.old_key, self.new_key])
        self.assertTrue(self.active)

        with self.assertRaises(Rejected):
            self.confirm_ssh(result, self.old_key)
        with self.assertRaises(Rejected):
            self.confirm_ssh(result, self.new_key, journal_port=55555)
        with self.assertRaises(Rejected):
            self.ssh.confirm_from_ssh(result["transaction"]["id"], result["confirmation_code"],
                                      "192.0.2.10 44444 192.0.2.2 22223")

        completed = self.confirm_ssh(result, self.new_key)
        self.assertEqual(completed["status"], "committed")
        snap = self.ssh.snapshot()
        self.assertTrue(snap["enabled"])
        self.assertEqual([key["fingerprint"] for key in snap["public_keys"]], [self.old_key, self.new_key])
        self.assertTrue(all(key["verified"] for key in snap["public_keys"]))

    def test_key_removal_requires_two_distinct_new_connections(self):
        self.seed_host_key()
        self.confirm_ssh(self.apply({"add_keys": [FIXTURE_SECOND_KEY]}), self.new_key)
        result = self.apply({"remove_keys": [self.old_key]})
        self.assertEqual(result["transaction"]["phase"], "trial")
        self.assertEqual((result["step"], result["steps"]), (1, 2))
        second = self.confirm_ssh(result, self.new_key)
        self.assertEqual(second["transaction"]["phase"], "final")
        self.assertEqual((second["step"], second["steps"]), (2, 2))
        self.assertNotEqual(second["confirmation_code"], result["confirmation_code"])
        completed = self.confirm_ssh(second, self.new_key, client_port=44445)
        self.assertEqual(completed["status"], "committed")
        self.assertEqual([key["fingerprint"] for key in self.ssh.snapshot()["public_keys"]], [self.new_key])
        self.assertTrue(self.ssh.snapshot()["public_keys"][0]["protected"])

    def test_disable_requires_manager_password_and_stops_dropbear(self):
        self.seed_host_key()
        self.store.write("admin.json", password_record("admin", "StrongPassw0rd!"))
        (self.store.directory / "admin.json").write_text(
            json.dumps(self.store.read("admin.json")), encoding="utf-8")
        (self.store.directory / "admin.json").chmod(0o600)
        result = self.apply({"enabled": False})
        self.assertEqual(result["transaction"]["phase"], "disable")
        self.assertEqual((result["step"], result["steps"]), (1, 1))
        self.assertFalse(self.active)
        self.assertIn("管理员密码", result["reason"])
        with self.assertRaises(Rejected):
            self.ssh.confirm_disable(result["transaction"]["id"], result["confirmation_code"], "wrong")
        self.now += 1
        completed = self.ssh.confirm_disable(result["transaction"]["id"], result["confirmation_code"], "StrongPassw0rd!")
        self.assertEqual(completed["status"], "committed")
        self.assertEqual(self.authorized_keys.read_text(), FIXTURE_KEY.strip() + "\n")
        self.assertEqual(self.authorized_keys.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.active)
        self.assertFalse(self.ssh.snapshot()["configured"]["enabled"])
        self.assertIs(self.store.read("ssh-state.json")["explicit"], True)

    def _admin(self):
        self.store.write("admin.json", password_record("admin", "StrongPassw0rd!"))
        (self.store.directory / "admin.json").write_text(
            json.dumps(self.store.read("admin.json")), encoding="utf-8")
        (self.store.directory / "admin.json").chmod(0o600)

    def test_disable_writes_persistent_marker_and_boot_reconcile_keeps_disabled(self):
        marker = self.store.directory.parent / "etc/ssh-disabled"
        self.seed_host_key()
        self._admin()
        result = self.apply({"enabled": False})
        self.assertTrue(marker.is_file(), "停用试运行即写入持久标记")
        self.assertTrue(self.ssh.snapshot()["boot_policy"]["marker_present"])
        completed = self.ssh.confirm_disable(result["transaction"]["id"], result["confirmation_code"], "StrongPassw0rd!")
        self.assertEqual(completed["status"], "committed")
        self.assertTrue(marker.is_file())
        # 模拟重启：官方 ConditionFileNotEmpty 以公钥非空重新拉起 dropbear。
        self.active = True
        self.now += 10
        reconciled = self.ssh.reconcile_boot()
        self.assertEqual(reconciled["status"], "stopped", reconciled)
        self.assertFalse(self.active)
        self.assertTrue(marker.is_file())
        self.assertFalse(self.ssh.snapshot()["enabled"])
        self.assertTrue(self.ssh.snapshot()["purge_available"])
        # 重新启用：试运行即移除标记；回退则重新写入。
        enabled = self.apply({"enabled": True})
        self.assertTrue(self.active)
        self.assertFalse(marker.exists())
        self.assertTrue(self.ssh.rollback(enabled["transaction"]["id"], True)["restored"])
        self.assertFalse(self.active)
        self.assertTrue(marker.is_file())
        self.assertEqual(self.ssh.reconcile_boot()["status"], "consistent")

    def test_reconcile_boot_refuses_to_stop_when_host_keys_diverged(self):
        self.seed_host_key()
        self._admin()
        result = self.apply({"enabled": False})
        self.ssh.confirm_disable(result["transaction"]["id"], result["confirmation_code"], "StrongPassw0rd!")
        self.authorized_keys.write_text(FIXTURE_SECOND_KEY.strip() + "\n", encoding="utf-8")
        self.active = True
        reconciled = self.ssh.reconcile_boot()
        self.assertEqual(reconciled["status"], "diverged")
        self.assertTrue(self.active)
        self.assertTrue(self.ssh.snapshot()["readonly"] is False)

    def test_production_marker_lives_on_the_data_partition_because_rootfs_is_read_only(self):
        from haos_manager import ssh_live
        # 实机根文件系统为只读 EROFS 且 /etc 没有可写覆盖层，标记放在 /etc 永远写不进去。
        self.assertEqual(str(ssh_live.DISABLED_MARKER), "/mnt/data/haos-manager/ssh-disabled")

    def test_boot_reconcile_does_not_disable_ssh_from_a_merely_observed_state(self):
        # 全新安装：开机对账先于 dropbear 运行，首次观测推导出的 enabled=false 不是用户的停用决定。
        marker = self.store.directory.parent / "etc/ssh-disabled"
        self.seed_host_key(active=False)
        reconciled = self.ssh.reconcile_boot()
        self.assertEqual(reconciled["status"], "unmanaged", reconciled)
        self.assertFalse(marker.exists())
        state = self.store.read("ssh-state.json")
        self.assertIs(state["explicit"], False)
        self.assertFalse(state["committed"]["enabled"])
        self.assertEqual(self.ssh.reconcile_boot()["status"], "unmanaged")
        self.assertFalse(marker.exists())
        # 旧版状态文件没有 origin 字段：revision 0 仍是推导值；经过过事务才视为用户明确提交。
        del state["explicit"]
        self.store.write("ssh-state.json", state)
        self.assertEqual(self.ssh.reconcile_boot()["status"], "unmanaged")
        self.assertFalse(marker.exists())
        state["revision"] = 3
        self.store.write("ssh-state.json", state)
        self.assertEqual(self.ssh.reconcile_boot()["status"], "consistent")
        self.assertTrue(marker.is_file())

    def test_boot_reconcile_reports_marker_failure_instead_of_claiming_consistency(self):
        self.seed_host_key()
        self._admin()
        result = self.apply({"enabled": False})
        self.ssh.confirm_disable(result["transaction"]["id"], result["confirmation_code"], "StrongPassw0rd!")
        blocker = self.store.directory.parent / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        self.ssh.disabled_marker = blocker / "ssh-disabled"
        self.active = False
        reconciled = self.ssh.reconcile_boot()
        self.assertFalse(reconciled["ok"])
        self.assertEqual(reconciled["status"], "marker_failed")
        self.assertIn("修正失败", reconciled["reason"])

    def test_purge_keys_requires_disabled_ssh_and_admin_password(self):
        self.seed_host_key()
        self._admin()
        with self.assertRaises(Rejected):
            self.ssh.purge_keys("StrongPassw0rd!")
        result = self.apply({"enabled": False})
        self.ssh.confirm_disable(result["transaction"]["id"], result["confirmation_code"], "StrongPassw0rd!")
        with self.assertRaises(Rejected):
            self.ssh.purge_keys("wrong")
        self.assertEqual(self.authorized_keys.read_text(), FIXTURE_KEY.strip() + "\n")
        revision = self.ssh.snapshot()["revision"]
        purged = self.ssh.purge_keys("StrongPassw0rd!")
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["status"], "purged")
        self.assertEqual(len(purged["removed"]), 1)
        self.assertEqual(self.authorized_keys.read_bytes(), b"")
        self.assertEqual(self.authorized_keys.stat().st_mode & 0o777, 0o600)
        snap = self.ssh.snapshot()
        self.assertEqual(snap["public_keys"], [])
        self.assertFalse(snap["purge_available"])
        self.assertFalse(snap["configured"]["enabled"])
        self.assertGreater(snap["revision"], revision)
        self.assertNotIn("ssh-transaction.json", self.store.memory)
        self.assertEqual(self.ssh.purge_keys("StrongPassw0rd!")["status"], "unchanged")
        with self.assertRaises(Rejected):
            self.ssh.preview({"enabled": True})
        preview = self.ssh.preview({"enabled": True, "add_keys": [FIXTURE_KEY]})
        self.assertTrue(preview["ok"], preview)

    def test_rollback_restores_previous_keys_and_service(self):
        self.seed_host_key()
        result = self.apply({"add_keys": [FIXTURE_SECOND_KEY]})
        self.assertEqual(result["transaction"]["phase"], "trial")
        rolled = self.ssh.rollback(result["transaction"]["id"], True)
        self.assertTrue(rolled["restored"])
        self.assertEqual(self.authorized_keys.read_text(), FIXTURE_KEY.strip() + "\n")
        self.assertTrue(self.active)
        self.assertIsNone(self.ssh.snapshot()["pending"])

    def test_expiry_and_boot_change_recover_or_require_manual_restore(self):
        self.seed_host_key()
        result = self.apply({"add_keys": [FIXTURE_SECOND_KEY]})
        self.now += self.ssh.TTL + 1
        self.ssh.expire()
        self.assertEqual(self.authorized_keys.read_text(), FIXTURE_KEY.strip() + "\n")
        self.assertTrue(self.active)
        self.assertEqual(self.ssh.snapshot()["last_transaction"]["phase"], "rolled_back")

        result = self.apply({"add_keys": [FIXTURE_SECOND_KEY]})
        self.boot_id_path.write_text("boot-changed-5678")
        self.ssh.boot_id = "boot-changed-5678"
        self.ssh.expire()
        self.assertEqual(self.ssh.snapshot()["last_transaction"]["phase"], "rolled_back")
        self.assertIn("重启", self.ssh.snapshot()["last_transaction"]["reason"])

        result = self.apply({"add_keys": [FIXTURE_SECOND_KEY]})
        self.now += self.ssh.TTL + 1
        with patch.object(self.ssh, "_install_host", side_effect=Rejected("host write failed")):
            self.ssh.expire()
        recovery = self.ssh.snapshot()["pending"]
        self.assertEqual(recovery["phase"], "recovery_required")
        self.assertFalse(recovery["restored"])

    def test_keygen_js_produces_openssh_private_key_matching_public_key(self):
        bundle = tweetnacl_bundle(self.tmp.name)
        runner = (
            "globalThis.nacl = require(process.argv[3]);"
            "require(process.argv[2]);"
            "HAOSKeyGen.generateEd25519('haos-rock5b-web').then((k) => {"
            "require('fs').writeFileSync(process.argv[1], k.privateKey);"
            "console.log(JSON.stringify(k));"
            "});"
        )
        output = subprocess.run(["node", "-e", runner, str(Path(self.tmp.name) / "generated.key"), str(ASSETS / "keygen.js"), str(bundle)],
                                capture_output=True, text=True, check=True)
        pair = json.loads(output.stdout.strip())
        private_path = Path(self.tmp.name) / "generated.key"
        private_path.chmod(0o600)
        self.assertIn("-----BEGIN OPENSSH PRIVATE KEY-----", pair["privateKey"])
        self.assertEqual(private_path.read_text(), pair["privateKey"])
        self.assertEqual(set(pair), {"publicKey", "privateKey", "comment"})
        self.assertTrue(pair["publicKey"].startswith("ssh-ed25519 "))
        self.assertTrue(pair["publicKey"].endswith(" haos-rock5b-web"))
        ssh_keygen = shutil.which("ssh-keygen")
        if ssh_keygen is not None:
            derived = subprocess.run([ssh_keygen, "-y", "-f", str(private_path)],
                                     capture_output=True, text=True, check=True)
            self.assertEqual(derived.stdout.strip(), pair["publicKey"])

    def test_operations_dispatch_uses_to_thread_for_production_ssh(self):
        from haos_manager.operations import Operations
        self.assertIn("ssh.confirm_disable", Operations.MUTATIONS)
        ops = Operations(self.store.directory, False)
        ops.store = self.store
        ops.ssh = self.ssh
        result = asyncio.run(ops.dispatch("ssh.preview", {"changes": {"enabled": True, "add_keys": [FIXTURE_SECOND_KEY]}}))
        self.assertTrue(result["ok"])
        self.assertFalse(result["fixture"])
        with patch.object(self.ssh, "confirm_disable", return_value={"ok": True, "status": "committed"}) as called:
            disabled = asyncio.run(ops.dispatch("ssh.confirm_disable", {
                "transaction_id": "a" * 32, "code": "b" * 32, "password": "password"}))
        self.assertEqual(disabled["status"], "committed")
        called.assert_called_once_with("a" * 32, "b" * 32, "password")
        ops.fixture = True
        disabled = asyncio.run(ops.dispatch("ssh.confirm_disable", {
            "transaction_id": "a" * 32, "code": "b" * 32, "password": "password"}))
        self.assertFalse(disabled["ok"])
        self.assertIn("隔离演示", disabled["reason"])

    def test_cli_ssh_confirm_requires_new_ssh_connection_and_code(self):
        from haos_manager import cli
        with patch.object(cli, "dependencies"), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "真实新 SSH 连接"):
                cli.ssh_confirm("a" * 32, "b" * 32)
        with patch.object(cli, "dependencies"), patch.dict(
                os.environ, {"SSH_CONNECTION": "192.0.2.10 44444 192.0.2.2 22222"}):
            with self.assertRaisesRegex(ValueError, "确认码无效"):
                cli.ssh_confirm("a" * 32, "short")
            with patch("haos_manager.ssh_live.LiveSSH") as constructor:
                instance = constructor.return_value
                instance.confirm_from_ssh.return_value = {"ok": True}
                cli.ssh_confirm("a" * 32, "b" * 32)
                instance.confirm_from_ssh.assert_called_once_with(
                    "a" * 32, "b" * 32, "192.0.2.10 44444 192.0.2.2 22222")


if __name__ == "__main__":
    unittest.main()
