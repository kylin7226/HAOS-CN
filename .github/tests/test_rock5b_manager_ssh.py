import asyncio
import copy
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
sys.path.insert(0, str(SOURCE))
from haos_manager.host import Host, Rejected, Store
from haos_manager.operations import Operations
from haos_manager.ssh import ConnectionProof, FIXTURE_KEY, FIXTURE_SECOND_KEY, SSH
from haos_manager.ssh_keys import parse_public_key


class SSHTransactionTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path("/never-created-ssh-fixture"), fixture=True)
        self.now = 100.0
        self.ssh = SSH(self.store, fixture=True, clock=lambda: self.now)
        self.original = self.ssh.snapshot()
        self.old_key = parse_public_key(FIXTURE_KEY)["fingerprint"]
        self.new_key = parse_public_key(FIXTURE_SECOND_KEY)["fingerprint"]

    def begin(self, **changes):
        preview = self.ssh.preview(changes)
        result = self.ssh.apply(preview["preview_token"], True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "awaiting_confirmation")
        return result

    def proof(self, fingerprint=None, **overrides):
        tx = self.ssh._transaction()
        self.now += 1
        proof = ConnectionProof("https" if tx["phase"] == "disable" else "ssh", self.ssh.boot_id,
                                tx["generation"], "a" * 32, self.now, tx["candidate"]["port"],
                                fingerprint or tx["expected"][0], True)
        return replace(proof, **overrides)

    def confirm(self, result, fingerprint=None, **overrides):
        return self.ssh.confirm(result["transaction"]["id"], result["confirmation_code"], self.proof(fingerprint, **overrides))

    def test_fixture_has_no_os_commands_connections_or_file_writes(self):
        with patch("subprocess.run", side_effect=AssertionError("host execution")), \
                patch("asyncio.open_unix_connection", side_effect=AssertionError("socket")), \
                patch("builtins.open", side_effect=AssertionError("file write")):
            result = self.begin(add_keys=[FIXTURE_SECOND_KEY])
            self.assertEqual(self.confirm(result)["status"], "committed")
        self.assertTrue(self.ssh.snapshot()["fixture"])

    def test_port_change_keeps_old_port_until_first_proof_then_needs_new_session(self):
        result = self.begin(port=22223)
        self.assertEqual(self.ssh.snapshot()["listening_ports"], [22222, 22223])
        self.assertEqual(self.ssh.snapshot()["configured"]["port"], 22222)
        second = self.confirm(result)
        self.assertEqual(second["transaction"]["phase"], "final")
        self.assertEqual(self.ssh.snapshot()["listening_ports"], [22223])
        with self.assertRaises(Rejected):
            self.confirm(second)
        completed = self.confirm(second, session_id="b" * 32)
        self.assertEqual(completed["status"], "committed")
        self.assertEqual(self.ssh.snapshot()["configured"]["port"], 22223)

    def test_new_key_addition_proves_the_new_key_without_restart_roundtrip(self):
        result = self.begin(add_keys=[FIXTURE_SECOND_KEY])
        self.assertEqual((result["step"], result["steps"]), (1, 1))
        self.assertEqual(len(self.ssh.snapshot()["public_keys"]), 2)
        with self.assertRaises(Rejected):
            self.confirm(result, self.old_key)
        completed = self.confirm(result, self.new_key)
        self.assertEqual(completed["status"], "committed")
        self.assertTrue(all(key["verified"] for key in self.ssh.snapshot()["public_keys"]))

    def test_last_verified_rescue_key_cannot_be_deleted_without_replacement(self):
        with self.assertRaises(Rejected):
            self.ssh.preview({"remove_keys": [self.old_key]})
        result = self.begin(add_keys=[FIXTURE_SECOND_KEY], remove_keys=[self.old_key])
        self.assertEqual((result["step"], result["steps"]), (1, 2))
        self.assertEqual(len(self.ssh.snapshot()["public_keys"]), 2)
        second = self.confirm(result, self.new_key)
        self.assertEqual(second["transaction"]["phase"], "final")
        self.assertEqual((second["step"], second["steps"]), (2, 2))
        completed = self.confirm(second, self.new_key, session_id="b" * 32)
        self.assertEqual(completed["status"], "committed")
        keys = self.ssh.snapshot()["public_keys"]
        self.assertEqual([key["fingerprint"] for key in keys], [self.new_key])
        self.assertTrue(keys[0]["protected"])

    def test_delete_other_key_retains_verified_rescue(self):
        self.confirm(self.begin(add_keys=[FIXTURE_SECOND_KEY]))
        result = self.begin(remove_keys=[self.old_key])
        second = self.confirm(result, self.new_key)
        self.confirm(second, self.new_key, session_id="b" * 32)
        self.assertEqual(len(self.ssh.snapshot()["public_keys"]), 1)

    def test_disable_uses_independent_https_authentication_not_old_ssh(self):
        result = self.begin(enabled=False)
        self.assertEqual((result["step"], result["steps"]), (1, 1))
        self.assertFalse(self.ssh.snapshot()["enabled"])
        self.assertTrue(self.ssh.snapshot()["configured"]["enabled"])
        with self.assertRaises(Rejected):
            self.confirm(result, transport="ssh")
        self.assertEqual(self.confirm(result)["status"], "committed")
        self.assertFalse(self.ssh.snapshot()["configured"]["enabled"])
        self.assertEqual(len(self.ssh.snapshot()["public_keys"]), 1)
        self.assertEqual(self.ssh.snapshot()["listening_ports"], [])

    def test_enable_after_disable_needs_new_ssh_proof(self):
        self.confirm(self.begin(enabled=False))
        result = self.begin(enabled=True)
        self.assertTrue(self.ssh.snapshot()["enabled"])
        with self.assertRaises(Rejected):
            self.confirm(result, transport="https")
        self.assertEqual(self.confirm(result)["status"], "committed")

    def test_invalid_port_duplicate_keys_and_injection_are_rejected(self):
        for changes in ({"port": 22}, {"port": True}, {"port": "22223"}, {"port": 65536},
                        {"port": 8443}, {"enabled": "false"}, {"enabled": False, "port": 22223},
                        {"add_keys": [FIXTURE_KEY]}, {"add_keys": [FIXTURE_SECOND_KEY, FIXTURE_SECOND_KEY]},
                        {"add_keys": ["command=\"id\" " + FIXTURE_SECOND_KEY]}, {"add_keys": []},
                        {"remove_keys": [self.old_key, self.old_key]}, {"remove_keys": ["SHA256:" + "A" * 43]},
                        {"argv": ["id"]}, {"unit": "[Service]"}, {"fixture": True}):
            with self.subTest(changes=changes), self.assertRaises((ValueError, TypeError)):
                self.ssh.preview(changes)
        self.assertIsNone(self.ssh.snapshot()["pending"])

    def test_config_network_only_also_blocks_ssh_changes(self):
        for source in ({"id": "boot-config", "present": True, "readable": True},
                       {"id": "usb-config", "present": True, "readable": True, "authorized_keys": FIXTURE_KEY},
                       {"id": "usb-config", "present": False, "readable": False}):
            self.ssh.sources = [source]
            with self.assertRaisesRegex(Rejected, "CONFIG"):
                self.ssh.preview({"port": 22223})
            snapshot = self.ssh.snapshot()
            self.assertTrue(snapshot["readonly"])
            self.assertFalse(snapshot["supported"])

    def test_config_change_between_preview_and_apply_is_rejected(self):
        preview = self.ssh.preview({"port": 22223})
        self.ssh.sources = [{"id": "boot-config", "present": True, "readable": True}]
        with self.assertRaises(Rejected):
            self.ssh.apply(preview["preview_token"], True)
        self.assertEqual(self.ssh.snapshot()["port"], 22222)

    def test_port_conflict_after_preview_is_rechecked(self):
        preview = self.ssh.preview({"port": 22223})
        self.ssh.occupied_ports.add(22223)
        with self.assertRaises(Rejected):
            self.ssh.apply(preview["preview_token"], True)
        self.assertIsNone(self.ssh.snapshot()["pending"])

    def test_config_change_after_apply_does_not_overwrite_external_source(self):
        result = self.begin(port=22223)
        source = {"id": "usb-config", "present": True, "readable": True, "authorized_keys": FIXTURE_SECOND_KEY}
        self.ssh.sources = [copy.deepcopy(source)]
        with self.assertRaises(Rejected):
            self.confirm(result)
        self.now += 300
        self.ssh.expire()
        self.assertEqual(self.ssh.snapshot()["pending"]["phase"], "recovery_required")
        self.assertEqual(self.ssh.sources, [source])
        self.assertFalse(self.ssh.snapshot()["pending"]["restored"])

    def test_preview_is_single_use_ttl_bound_and_pending_blocks_new_changes(self):
        preview = self.ssh.preview({"port": 22223})
        self.assertEqual(preview["expires_in"], 120)
        self.now += 120
        with self.assertRaises(Rejected):
            self.ssh.apply(preview["preview_token"], True)
        result = self.begin(port=22223)
        with self.assertRaises(Rejected):
            self.ssh.preview({"port": 22224})
        with self.assertRaises(Rejected):
            self.ssh.apply(preview["preview_token"], True)
        self.assertEqual(self.ssh.snapshot()["pending"]["id"], result["transaction"]["id"])

    def test_stale_preview_is_rejected_after_commit(self):
        stale = self.ssh.preview({"port": 22223})
        self.confirm(self.begin(add_keys=[FIXTURE_SECOND_KEY]))
        with self.assertRaises(Rejected):
            self.ssh.apply(stale["preview_token"], True)

    def test_old_session_wrong_boot_generation_port_or_auth_cannot_confirm(self):
        result = self.begin(port=22223)
        started = self.ssh._transaction()["phase_started"]
        for overrides in ({"started_mono": started - 2}, {"started_mono": float("nan")},
                          {"started_mono": float("inf")}, {"boot_id": "other-boot"},
                          {"generation": "other-generation"}, {"authenticated": False},
                          {"port": 22222}, {"fingerprint": "unrecognized"}, {"transport": "tcp"}):
            with self.subTest(overrides=overrides), self.assertRaises(Rejected):
                self.confirm(result, **overrides)
        # journal 整秒截断：认证落在挑战同一秒内（mono 略早于 phase_started）必须可确认。
        same_second = self.ssh.confirm(result["transaction"]["id"], result["confirmation_code"],
                                      self.proof(started_mono=started - 0.5))
        self.assertTrue(same_second["ok"], same_second)
        with self.assertRaises(Rejected):
            self.ssh.confirm(result["transaction"]["id"], "f" * 32, self.proof())

    def test_confirmation_code_is_rotated_hashed_and_not_exposed_in_snapshot(self):
        result = self.begin(port=22223)
        raw = result["confirmation_code"]
        self.assertNotIn(raw, json.dumps(self.store.memory))
        self.assertNotIn(raw, json.dumps(self.ssh.snapshot()))
        second = self.confirm(result)
        self.assertNotEqual(raw, second["confirmation_code"])
        with self.assertRaises(Rejected):
            self.ssh.confirm(second["transaction"]["id"], raw, self.proof(session_id="b" * 32))

    def test_timeout_restores_old_state_without_browser_or_confirmation(self):
        self.begin(port=22223)
        self.now += 300
        self.ssh.expire()
        snapshot = self.ssh.snapshot()
        self.assertIsNone(snapshot["pending"])
        self.assertEqual(snapshot["port"], 22222)
        self.assertTrue(snapshot["last_transaction"]["restored"])

    def test_broker_restart_keeps_recovery_reference_and_reboot_rolls_back(self):
        result = self.begin(port=22223)
        restarted = SSH(self.store, fixture=True, clock=lambda: self.now)
        self.assertEqual(restarted.snapshot()["pending"]["id"], result["transaction"]["id"])
        restarted.boot_id = "new-boot"
        restarted.expire()
        self.assertEqual(restarted.snapshot()["port"], 22222)
        self.assertTrue(restarted.snapshot()["last_transaction"]["restored"])

    def test_committed_configuration_survives_adapter_reconstruction(self):
        self.confirm(self.begin(enabled=False))
        restarted = SSH(self.store, fixture=True, clock=lambda: self.now)
        self.assertFalse(restarted.snapshot()["configured"]["enabled"])
        self.assertIsNone(restarted.snapshot()["pending"])

    def test_apply_and_final_readback_failure_report_failure_and_restore(self):
        for failure in ("write_trial", "readback"):
            preview = self.ssh.preview({"port": 22223})
            self.ssh.fail_next.add(failure)
            result = self.ssh.apply(preview["preview_token"], True)
            self.assertFalse(result["ok"])
            self.assertTrue(result["restored"])
            self.assertEqual(self.ssh.snapshot()["port"], 22222)
        result = self.begin(port=22223)
        self.ssh.fail_next.add("write_final")
        restored = self.confirm(result)
        self.assertFalse(restored["ok"])
        self.assertTrue(restored["restored"])

    def test_failed_rollback_can_be_retried_idempotently_from_transaction_id(self):
        result = self.begin(port=22223)
        self.ssh.fail_next.add("rollback")
        failed = self.ssh.rollback(result["transaction"]["id"], True)
        self.assertFalse(failed["restored"])
        self.assertEqual(failed["transaction"]["phase"], "recovery_required")
        retry = self.ssh.rollback(result["transaction"]["id"], True)
        self.assertTrue(retry["restored"])
        self.assertEqual(retry, self.ssh.rollback(result["transaction"]["id"], True))

    def test_corrupt_final_candidate_cannot_disable_with_ssh_proof(self):
        result = self.confirm(self.begin(port=22223))
        proof = self.proof(session_id="b" * 32)
        transaction = self.store.read("ssh-transaction.json")
        transaction["candidate"]["enabled"] = False
        self.store.write("ssh-transaction.json", transaction)
        before = self.store.read("ssh-state.json")
        with self.assertRaises(Rejected):
            self.ssh.confirm(result["transaction"]["id"], result["confirmation_code"], proof)
        self.assertEqual(self.store.read("ssh-state.json"), before)

    def test_corrupt_restored_phase_cannot_report_success(self):
        result = self.begin(port=22223)
        transaction = self.store.read("ssh-transaction.json")
        transaction.update(phase="rolled_back", restored=False, reason="corrupt fixture")
        self.store.write("ssh-transaction.json", transaction)
        with self.assertRaises(Rejected):
            self.ssh.rollback(result["transaction"]["id"], True)
        transaction["restored"] = True
        self.store.write("ssh-transaction.json", transaction)
        with self.assertRaises(Rejected):
            self.ssh.rollback(result["transaction"]["id"], True)
        with self.assertRaises(Rejected):
            self.ssh.snapshot()
        self.assertEqual(self.ssh._state()["ports"], [22222, 22223])

    def test_null_or_missing_state_with_history_never_restores_fixture_defaults(self):
        self.confirm(self.begin(enabled=False))
        self.store.write("ssh-state.json", None)
        with self.assertRaises(Rejected):
            self.ssh.snapshot()
        del self.store.memory["ssh-state.json"]
        with self.assertRaises(Rejected):
            self.ssh.snapshot()
        self.store.write("ssh-transaction.json", None)
        with self.assertRaises(Rejected):
            self.ssh.snapshot()

    def test_corrupt_records_are_rejected_without_mutation(self):
        self.begin(port=22223)
        original = copy.deepcopy(self.store.memory)
        for name, field, value in (("ssh-state.json", "ports", [[22222]]),
                                   ("ssh-transaction.json", "candidate", None),
                                   ("ssh-transaction.json", "expected", ["bad"]),
                                   ("ssh-transaction.json", "old", None),
                                   ("ssh-transaction.json", "phase_started", float("nan")),
                                   ("ssh-transaction.json", "kind", "disable")):
            with self.subTest(field=field):
                self.store.memory = copy.deepcopy(original)
                self.store.memory[name][field] = value
                with self.assertRaises(Rejected):
                    self.ssh.snapshot()
                self.assertEqual(self.store.memory["ssh-state.json"], original["ssh-state.json"] if name != "ssh-state.json" else {**original[name], field: value})

    def test_revision_exhaustion_does_not_wrap(self):
        state = self.ssh._state()
        state["revision"] = 2**53 - 3
        self.store.write("ssh-state.json", state)
        preview = self.ssh.preview({"port": 22223})
        with self.assertRaises(Rejected):
            self.ssh.apply(preview["preview_token"], True)
        self.assertEqual(self.ssh.snapshot()["revision"], 2**53 - 3)

    def test_legacy_host_apply_never_bypasses_transaction_in_fixture(self):
        host = Host(fixture=True)
        self.assertTrue(host.apply("ssh", {"port": 22223}, 0)["readonly"])
        self.assertEqual(host.settings["ssh"]["port"], 22222)


class SSHOperationTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_api_contract_and_production_cannot_enable_fixture_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            fixture = Operations(path / "fixture", fixture=True)
            preview = await fixture.dispatch("ssh.preview", {"changes": {"port": 22223}})
            self.assertTrue(preview["ok"])
            applied = await fixture.dispatch("ssh.apply", {"preview_token": preview["preview_token"], "confirm": True})
            self.assertEqual(applied["status"], "awaiting_confirmation")
            self.assertNotIn("task", applied)
            snapshot = await fixture.dispatch("snapshot", {})
            self.assertEqual(snapshot["host"]["ssh"]["pending"]["id"], applied["transaction"]["id"])
            self.assertEqual(snapshot["settings"]["ssh"], snapshot["host"]["ssh"])
            legacy = await fixture.dispatch("config.apply", {"service": "ssh", "changes": {"port": 22224}, "revision": 0})
            self.assertTrue(legacy["readonly"])
            production = Operations(path / "production")
            with patch("haos_manager.operations.os.geteuid", return_value=0), \
                    patch("subprocess.run", side_effect=AssertionError("host command")), \
                    patch("builtins.open", side_effect=AssertionError("host file")):
                for operation, params in (("ssh.snapshot", {}), ("ssh.preview", {"changes": {"port": 22223}}),
                                          ("ssh.apply", {"preview_token": "A" * 43, "confirm": True}),
                                          ("ssh.rollback", {"transaction_id": "a" * 32, "confirm": True}),
                                          ("demo.sshproof", {"transaction_id": "a" * 32, "code": "b" * 32})):
                    result = await production.dispatch(operation, params)
                    self.assertFalse(result["ok"], result)
                    self.assertNotIn("confirmation_code", result)
            self.assertEqual(list(path.iterdir()), [])

    async def test_client_cannot_submit_proof_or_control_fixture_and_paths(self):
        fixture = Operations(Path("/never-created-ssh-fixture"), fixture=True)
        for operation, params in (("ssh.preview", {"changes": {"port": 22223}, "fixture": True}),
                                  ("ssh.apply", {"preview_token": "A" * 43, "confirm": True, "proof": {"authenticated": True}}),
                                  ("ssh.confirm", {"proof": {"authenticated": True}}),
                                  ("ssh.snapshot", {"path": "/root/.ssh"}),
                                  ("demo.sshproof", {"transaction_id": "a" * 32, "code": "b" * 32, "proof": True})):
            self.assertFalse((await fixture.dispatch(operation, params))["ok"])


if __name__ == "__main__":
    unittest.main()
