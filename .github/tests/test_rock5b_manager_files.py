"""Isolated file-management tests: temp roots only, no board or host writes."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
sys.path.insert(0, str(SOURCE))
from haos_manager import files as files_module
from haos_manager.files import Files, TMP_PREFIX
from haos_manager.host import Rejected, Store
from haos_manager.operations import Operations


def b64(data):
    return base64.b64encode(data).decode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ProductionFilesBase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="manager-files-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.data = self.base / "data"
        self.boot = self.base / "boot"
        self.etc = self.base / "etc"
        for directory in (self.data, self.boot, self.etc):
            directory.mkdir()
        self.roots = {
            "data": {"path": str(self.data), "readonly": False, "description": "data"},
            "boot": {"path": str(self.boot), "readonly": False, "vfat": True, "description": "boot"},
            "etc": {"path": str(self.etc), "readonly": True, "description": "etc"},
        }
        self.store = Store(self.base / "unused", fixture=True)
        self.files = Files(self.base / "unused", store=self.store, roots=self.roots)

    def handle(self, operation, **params):
        return self.files.handle(operation, params)

    def rejected(self, operation, **params):
        with self.assertRaises(Rejected):
            self.files.handle(operation, params)

    def write(self, name, data, mode=0o644):
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)
        return path


class PathSafetyTests(ProductionFilesBase):
    def test_invalid_paths_and_roots_are_rejected(self):
        for path in ("/abs", "../escape", "a/../b", "a//b", "./a", "a/.", "a\x00b", "a\nb", "x" * 256):
            self.rejected("files.list", root="data", path=path)
        self.rejected("files.list", root="unknown", path="")
        self.rejected("files.list", root="DATA", path="")
        self.rejected("files.read", root="data", path="")

    def test_symlink_directory_and_file_are_never_followed(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret").write_text("secret")
        (self.data / "escape").symlink_to(outside, target_is_directory=True)
        (self.data / "link.txt").symlink_to(outside / "secret")
        self.rejected("files.list", root="data", path="escape")
        self.rejected("files.read", root="data", path="escape/secret")
        self.rejected("files.read", root="data", path="link.txt")
        self.rejected("files.save", root="data", path="link.txt", content=b64(b"x"), expected_sha256=digest(b"secret"))
        self.rejected("files.delete", root="data", path="link.txt", confirm=True)
        self.rejected("files.download", root="data", path="link.txt")
        listing = self.handle("files.list", root="data", path="")
        kinds = {entry["name"]: entry["type"] for entry in listing["entries"]}
        self.assertEqual(kinds["escape"], "symlink")
        self.assertEqual(kinds["link.txt"], "symlink")
        self.assertEqual((outside / "secret").read_text(), "secret")

    def test_special_files_are_rejected(self):
        os.mkfifo(self.data / "fifo")
        self.rejected("files.read", root="data", path="fifo")
        self.rejected("files.save", root="data", path="fifo", content=b64(b"x"), expected_sha256=digest(b""))
        self.rejected("files.delete", root="data", path="fifo", confirm=True)
        listing = self.handle("files.list", root="data", path="")
        self.assertEqual({e["name"]: e["type"] for e in listing["entries"]}["fifo"], "other")

    def test_protected_manager_directory_is_blocked(self):
        protected = self.data / "haos-manager"
        protected.mkdir()
        (protected / "admin.json").write_text("{}")
        with patch.object(files_module, "PROTECTED", str(protected)):
            self.rejected("files.list", root="data", path="haos-manager")
            self.rejected("files.read", root="data", path="haos-manager/admin.json")
            self.rejected("files.save", root="data", path="haos-manager/admin.json", content=b64(b"x"), expected_sha256=digest(b"{}"))
            self.rejected("files.delete", root="data", path="haos-manager", confirm=True)
            self.rejected("files.rename", root="data", path="notes.txt", new_path="haos-manager/notes.txt")
        listing = self.handle("files.list", root="data", path="")
        self.assertNotIn("haos-manager", [e["name"] for e in listing["entries"]])

    def test_readonly_root_and_vfat_confirmation_gate(self):
        result = self.handle("files.mkdir", root="etc", path="x")
        self.assertTrue(result["disabled"])
        self.assertFalse((self.etc / "x").exists())
        result = self.handle("files.save", root="boot", path="n.txt", create=True, content=b64(b"x"))
        self.assertTrue(result["disabled"])
        self.assertFalse((self.boot / "n.txt").exists())
        self.assertTrue(self.handle("files.save", root="boot", path="n.txt", create=True, content=b64(b"x"), confirm=True)["ok"])
        self.assertTrue((self.boot / "n.txt").exists())


class ListReadSaveTests(ProductionFilesBase):
    def test_listing_sorts_hidden_pagination_and_skips_temp(self):
        for name in ("b.txt", "a.txt", "sub", ".hidden", TMP_PREFIX + "dead"):
            if name == "sub":
                (self.data / name).mkdir()
            else:
                (self.data / name).write_text("x")
        listing = self.handle("files.list", root="data", path="")
        self.assertEqual([e["name"] for e in listing["entries"]], ["sub", "a.txt", "b.txt"])
        self.assertEqual(listing["total"], 3)
        hidden = self.handle("files.list", root="data", path="", show_hidden=True)
        self.assertIn(".hidden", [e["name"] for e in hidden["entries"]])
        self.assertNotIn(TMP_PREFIX + "dead", [e["name"] for e in hidden["entries"]])
        page = self.handle("files.list", root="data", path="", limit=2)
        self.assertEqual(len(page["entries"]), 2)
        self.assertEqual(page["next_cursor"], 2)
        rest = self.handle("files.list", root="data", path="", cursor=2, limit=2)
        self.assertEqual([e["name"] for e in rest["entries"]], ["b.txt"])
        self.assertIsNone(rest["next_cursor"])

    def test_read_text_binary_oversize_and_invalid_utf8(self):
        self.write("text.txt", "你好\nworld\n".encode("utf-8"))
        result = self.handle("files.read", root="data", path="text.txt")
        self.assertTrue(result["text"])
        self.assertTrue(result["editable"])
        self.assertEqual(base64.b64decode(result["content"]), "你好\nworld\n".encode("utf-8"))
        self.assertEqual(result["newline"], "lf")
        self.assertEqual(result["sha256"], digest("你好\nworld\n".encode("utf-8")))
        self.write("bin.bin", bytes(range(256)))
        self.assertFalse(self.handle("files.read", root="data", path="bin.bin")["text"])
        self.write("bad.txt", b"\xff\xfe")
        self.assertFalse(self.handle("files.read", root="data", path="bad.txt")["text"])
        self.write("big.txt", b"x" * (files_module.TEXT_LIMIT + 1))
        big = self.handle("files.read", root="data", path="big.txt")
        self.assertFalse(big["text"])
        self.assertNotIn("content", big)
        crlf = self.handle("files.read", root="data", path="text.txt")
        self.write("crlf.txt", b"a\r\nb\r\n")
        self.assertEqual(self.handle("files.read", root="data", path="crlf.txt")["newline"], "crlf")
        self.write("mixed.txt", b"a\r\nb\n")
        self.assertEqual(self.handle("files.read", root="data", path="mixed.txt")["newline"], "mixed")
        self.assertTrue(crlf["ok"])

    def test_hardlinked_file_is_not_editable(self):
        path = self.write("a.txt", b"hello")
        os.link(path, self.data / "a.link")
        result = self.handle("files.read", root="data", path="a.txt")
        self.assertFalse(result["editable"])
        self.rejected("files.save", root="data", path="a.txt", content=b64(b"x"), expected_sha256=digest(b"hello"))
        self.assertEqual(path.read_bytes(), b"hello")

    def test_save_preserves_mode_owner_and_clears_setuid(self):
        path = self.write("a.txt", b"hello", mode=0o640)
        before = path.stat()
        result = self.handle("files.save", root="data", path="a.txt", content=b64(b"world"), expected_sha256=digest(b"hello"))
        self.assertTrue(result["ok"])
        after = path.stat()
        self.assertEqual(path.read_bytes(), b"world")
        self.assertEqual(stat.S_IMODE(after.st_mode), 0o640)
        self.assertEqual((after.st_uid, after.st_gid), (before.st_uid, before.st_gid))
        self.assertEqual(after.st_ino != before.st_ino, True)  # atomic replace
        self.assertEqual([n for n in os.listdir(self.data) if n.startswith(TMP_PREFIX)], [])
        path.chmod(0o4640)
        result = self.handle("files.save", root="data", path="a.txt", content=b64(b"again"), expected_sha256=digest(b"world"))
        self.assertTrue(result["ok"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o6000, 0)

    def test_save_conflict_on_sha_or_mtime_and_create_rules(self):
        self.write("a.txt", b"hello")
        result = self.handle("files.save", root="data", path="a.txt", content=b64(b"x"), expected_sha256=digest(b"other"))
        self.assertTrue(result["conflict"])
        self.assertEqual((self.data / "a.txt").read_bytes(), b"hello")
        read = self.handle("files.read", root="data", path="a.txt")
        result = self.handle("files.save", root="data", path="a.txt", content=b64(b"x"),
                             expected_sha256=read["sha256"], expected_mtime_ns=read["mtime_ns"] + 1)
        self.assertTrue(result["conflict"])
        self.rejected("files.save", root="data", path="a.txt", content=b64(b"x"))  # missing expected_sha256
        self.rejected("files.save", root="data", path="missing.txt", content=b64(b"x"), expected_sha256=digest(b""))
        self.rejected("files.save", root="data", path="a.txt", create=True, content=b64(b"x"))
        self.assertTrue(self.handle("files.save", root="data", path="new.txt", create=True, content=b64(b"new"))["ok"])
        self.assertEqual((self.data / "new.txt").read_bytes(), b"new")
        self.rejected("files.save", root="data", path="new.txt", content=b64(b"\x00"))
        self.rejected("files.save", root="data", path="new.txt", content=b64(b"\xff"))
        self.rejected("files.save", root="data", path="new.txt", content=b64(b"x" * (files_module.TEXT_LIMIT + 1)))

    def test_vfat_save_skips_chmod_and_keeps_content(self):
        self.assertTrue(self.handle("files.save", root="boot", path="config.txt", create=True, content=b64(b"boot"), confirm=True)["ok"])
        read = self.handle("files.read", root="boot", path="config.txt")
        result = self.handle("files.save", root="boot", path="config.txt", content=b64(b"boot2"),
                             expected_sha256=read["sha256"], confirm=True)
        self.assertTrue(result["ok"])
        self.assertEqual((self.boot / "config.txt").read_bytes(), b"boot2")


class UploadDownloadTests(ProductionFilesBase):
    def upload(self, name, payload, **extra):
        begin = self.handle("files.upload", phase="begin", root="data", path=name, size=len(payload), sha256=digest(payload), **extra)
        self.assertTrue(begin["ok"], begin)
        token = begin["token"]
        offset = 0
        chunk = files_module.CHUNK_LIMIT
        while offset < len(payload):
            part = payload[offset:offset + chunk]
            result = self.handle("files.upload", phase="chunk", token=token, offset=offset, data=b64(part))
            self.assertTrue(result["ok"])
            offset = result["offset"]
        return token, self.handle("files.upload", phase="finish", token=token)

    def test_multichunk_upload_roundtrip_and_download_identity(self):
        payload = bytes(range(256)) * 2000  # 512000 bytes, > 2 chunks
        token, finish = self.upload("big.bin", payload)
        self.assertTrue(finish["ok"])
        self.assertEqual(finish["sha256"], digest(payload))
        self.assertEqual((self.data / "big.bin").read_bytes(), payload)
        self.assertNotIn(token, self.files.uploads)
        first = self.handle("files.download", root="data", path="big.bin")
        self.assertTrue(first["ok"])
        self.assertEqual(first["size"], len(payload))
        assembled = base64.b64decode(first["data"])
        offset = len(assembled)
        while not first["eof"]:
            first = self.handle("files.download", root="data", path="big.bin", offset=offset, identity=first["identity"])
            self.assertTrue(first["ok"])
            part = base64.b64decode(first["data"])
            assembled += part
            offset += len(part)
        self.assertEqual(assembled, payload)
        bad = dict(self.handle("files.download", root="data", path="big.bin")["identity"])
        bad["mtime_ns"] += 1
        conflict = self.handle("files.download", root="data", path="big.bin", offset=10, identity=bad)
        self.assertTrue(conflict["conflict"])
        self.rejected("files.download", root="data", path="big.bin", offset=len(payload) + 1)

    def test_upload_checksum_offset_size_and_slot_limits(self):
        begin = self.handle("files.upload", phase="begin", root="data", path="bad.bin", size=3, sha256="0" * 64)
        token = begin["token"]
        self.handle("files.upload", phase="chunk", token=token, offset=0, data=b64(b"abc"))
        self.rejected("files.upload", phase="finish", token=token)
        self.assertFalse((self.data / "bad.bin").exists())
        self.assertEqual([n for n in os.listdir(self.data) if n.startswith(TMP_PREFIX)], [])
        begin = self.handle("files.upload", phase="begin", root="data", path="off.bin", size=4)
        self.rejected("files.upload", phase="chunk", token=begin["token"], offset=2, data=b64(b"ab"))
        self.rejected("files.upload", phase="chunk", token=begin["token"], offset=0, data=b64(b"abcde"))
        self.rejected("files.upload", phase="finish", token=begin["token"])  # incomplete
        self.handle("files.upload", phase="abort", token=begin["token"])
        self.assertEqual([n for n in os.listdir(self.data) if n.startswith(TMP_PREFIX)], [])
        tokens = []
        for index in range(files_module.MAX_UPLOADS):
            tokens.append(self.handle("files.upload", phase="begin", root="data", path=f"s{index}.bin", size=1)["token"])
        self.rejected("files.upload", phase="begin", root="data", path="extra.bin", size=1)
        for token in tokens:
            self.handle("files.upload", phase="abort", token=token)

    def test_upload_overwrite_requires_confirm_and_expected_digest(self):
        self.write("a.txt", b"hello")
        self.rejected("files.upload", phase="begin", root="data", path="a.txt", size=1)
        blocked = self.handle("files.upload", phase="begin", root="data", path="a.txt", size=1, overwrite=True)
        self.assertTrue(blocked["disabled"])
        conflict = self.handle("files.upload", phase="begin", root="data", path="a.txt", size=1,
                               overwrite=True, confirm=True, expected_sha256=digest(b"other"))
        self.assertTrue(conflict["conflict"])
        token, finish = self.upload("a.txt", b"world", overwrite=True, confirm=True, expected_sha256=digest(b"hello"))
        self.assertTrue(finish["ok"])
        self.assertEqual((self.data / "a.txt").read_bytes(), b"world")

    def test_upload_expiry_and_stale_restart_cleanup(self):
        begin = self.handle("files.upload", phase="begin", root="data", path="expire.bin", size=1)
        token = begin["token"]
        tmp = self.files.uploads[token]["tmp_name"]
        self.assertTrue((self.data / tmp).exists())
        self.files.clock = lambda: time.monotonic() + files_module.UPLOAD_TTL + 1
        self.rejected("files.upload", phase="chunk", token=token, offset=0, data=b64(b"x"))
        self.assertFalse((self.data / tmp).exists())
        self.files.clock = time.monotonic
        stale = TMP_PREFIX + "stale123"
        (self.data / stale).write_text("stale")
        self.store.write("uploads.json", {"version": 1, "uploads": [
            {"root": "data", "path": "ghost.txt", "tmp_name": stale}]})
        restarted = Files(self.base / "unused", store=self.store, roots=self.roots)
        restarted.handle("files.roots", {})
        self.assertFalse((self.data / stale).exists())
        self.assertEqual(self.store.read("uploads.json")["uploads"], [])

    def test_download_rejects_oversize_and_special(self):
        self.write("big.bin", b"x" * (files_module.TRANSFER_LIMIT + 1))
        self.rejected("files.download", root="data", path="big.bin")
        os.mkfifo(self.data / "fifo")
        self.rejected("files.download", root="data", path="fifo")


class MkdirRenameDeleteTests(ProductionFilesBase):
    def test_mkdir_rename_and_delete_rules(self):
        self.assertTrue(self.handle("files.mkdir", root="data", path="sub")["ok"])
        self.rejected("files.mkdir", root="data", path="sub")
        self.write("sub/a.txt", b"a")
        self.assertTrue(self.handle("files.rename", root="data", path="sub/a.txt", new_path="sub/b.txt")["ok"])
        self.assertFalse((self.data / "sub/a.txt").exists())
        self.assertEqual((self.data / "sub/b.txt").read_bytes(), b"a")
        self.rejected("files.rename", root="data", path="sub/b.txt", new_path="sub/b.txt")
        self.write("sub/c.txt", b"c")
        self.rejected("files.rename", root="data", path="sub/b.txt", new_path="sub/c.txt")
        self.rejected("files.rename", root="data", path="missing", new_path="sub/x")
        self.rejected("files.rename", root="data", path="sub/b.txt", new_path="../escape")
        blocked = self.handle("files.delete", root="data", path="sub/b.txt", confirm=False)
        self.assertTrue(blocked["disabled"])
        self.rejected("files.delete", root="data", path="sub", confirm=True)  # non-empty
        self.assertTrue(self.handle("files.delete", root="data", path="sub/b.txt", confirm=True)["ok"])
        self.assertTrue(self.handle("files.delete", root="data", path="sub/c.txt", confirm=True)["ok"])
        self.assertTrue(self.handle("files.delete", root="data", path="sub", confirm=True)["ok"])
        self.assertFalse((self.data / "sub").exists())
        self.rejected("files.delete", root="data", path="sub", confirm=True)

class FixtureFilesTests(unittest.TestCase):
    def setUp(self):
        self.files = Files("/fixture/never-created", fixture=True)

    def handle(self, operation, **params):
        return self.files.handle(operation, params)

    def test_fixture_is_deterministic_and_memory_only(self):
        other = Files("/fixture/never-created", fixture=True)
        self.assertEqual(self.handle("files.list", root="data", path=""),
                         other.handle("files.list", {"root": "data", "path": ""}))
        self.assertEqual(self.handle("files.roots"), other.handle("files.roots", {}))
        self.assertFalse(Path("/fixture/never-created").exists())
        listing = self.handle("files.list", root="data", path="")
        self.assertNotIn("haos-manager", [e["name"] for e in listing["entries"]])

    def test_fixture_read_save_conflict_and_readonly(self):
        read = self.handle("files.read", root="data", path="notes.txt")
        self.assertTrue(read["text"])
        content = base64.b64decode(read["content"]) + b"extra\n"
        saved = self.handle("files.save", root="data", path="notes.txt", content=b64(content), expected_sha256=read["sha256"])
        self.assertTrue(saved["ok"])
        conflict = self.handle("files.save", root="data", path="notes.txt", content=b64(b"x"), expected_sha256=read["sha256"])
        self.assertTrue(conflict["conflict"])
        self.assertFalse(self.handle("files.read", root="data", path="binary.bin")["text"])
        self.assertTrue(self.handle("files.save", root="etc", path="hostname", content=b64(b"x"), expected_sha256=digest(b"homeassistant\n"))["disabled"])
        with self.assertRaises(Rejected):
            self.handle("files.list", root="data", path="haos-manager")
        with self.assertRaises(Rejected):
            self.handle("files.list", root="data", path="../etc")

    def test_fixture_upload_download_and_mutations(self):
        payload = b"demo upload"
        begin = self.handle("files.upload", phase="begin", root="data", path="up.bin", size=len(payload), sha256=digest(payload))
        token = begin["token"]
        self.handle("files.upload", phase="chunk", token=token, offset=0, data=b64(payload))
        finish = self.handle("files.upload", phase="finish", token=token)
        self.assertTrue(finish["ok"])
        download = self.handle("files.download", root="data", path="up.bin")
        self.assertEqual(base64.b64decode(download["data"]), payload)
        self.assertTrue(download["eof"])
        self.assertTrue(self.handle("files.mkdir", root="data", path="newdir")["ok"])
        self.assertTrue(self.handle("files.rename", root="data", path="up.bin", new_path="newdir/up.bin")["ok"])
        self.assertTrue(self.handle("files.delete", root="data", path="newdir/up.bin", confirm=True)["ok"])
        self.assertTrue(self.handle("files.delete", root="data", path="newdir", confirm=True)["ok"])
        self.assertTrue(self.handle("files.mkdir", root="boot", path="x")["disabled"])
        self.assertTrue(self.handle("files.mkdir", root="boot", path="x", confirm=True)["ok"])


class OperationsFilesTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixture_dispatch_routes_files_operations(self):
        ops = Operations(Path("/fixture/never-created"), fixture=True)
        listing = await ops.dispatch("files.list", {"root": "data", "path": ""})
        self.assertTrue(listing["ok"])
        read = await ops.dispatch("files.read", {"root": "data", "path": "notes.txt"})
        saved = await ops.dispatch("files.save", {"root": "data", "path": "notes.txt",
                                                  "content": read["content"], "expected_sha256": read["sha256"]})
        self.assertTrue(saved["ok"])
        self.assertTrue(files_module.FILE_MUTATIONS <= Operations.MUTATIONS)
        self.assertFalse(files_module.FILE_OPERATIONS & {"snapshot", "ha.action"})

    async def test_production_file_mutations_require_root_broker(self):
        with tempfile.TemporaryDirectory() as directory:
            ops = Operations(Path(directory) / "prod", fixture=False)
            for operation, params in (
                    ("files.save", {"root": "data", "path": "x", "content": b64(b"x")}),
                    ("files.upload", {"phase": "begin", "root": "data", "path": "x", "size": 1}),
                    ("files.mkdir", {"root": "data", "path": "x"}),
                    ("files.rename", {"root": "data", "path": "x", "new_path": "y"}),
                    ("files.delete", {"root": "data", "path": "x", "confirm": True})):
                result = await ops.dispatch(operation, params)
                self.assertTrue(result["disabled"], (operation, result))
                self.assertIn("root", result["reason"])


class BrokerFilesTests(unittest.IsolatedAsyncioTestCase):
    async def test_files_are_synchronous_audited_and_keep_conflict_reason(self):
        from haos_manager.auth import atomic_json, password_record
        from haos_manager.broker import Broker
        from haos_manager.protocol import rpc
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            atomic_json(root / "admin.json", password_record("admin", "fixture-only-password"))
            ops = Operations(root / "state", fixture=True)
            broker = Broker(root, os.geteuid(), ops, fixture=True)
            path = str(root / "broker.sock")
            task = asyncio.create_task(broker.start(path))
            try:
                for _ in range(100):
                    if broker.server:
                        break
                    await asyncio.sleep(0.01)

                async def call(operation, params=None):
                    return await rpc(path, operation, params, uid=os.geteuid())

                listing = await call("files.list", {"root": "data", "path": ""})
                self.assertTrue(listing["ok"])
                self.assertNotIn("task", listing)
                read = await call("files.read", {"root": "data", "path": "notes.txt"})
                conflict = await call("files.save", {"root": "data", "path": "notes.txt",
                                                     "content": b64(b"x"), "expected_sha256": digest(b"wrong")})
                self.assertTrue(conflict["conflict"])
                self.assertIn("重新加载", conflict["reason"])
                saved = await call("files.save", {"root": "data", "path": "notes.txt",
                                                  "content": read["content"], "expected_sha256": read["sha256"]})
                self.assertTrue(saved["ok"])
                begin = await call("files.upload", {"phase": "begin", "root": "data", "path": "u.bin", "size": 1})
                await call("files.upload", {"phase": "chunk", "token": begin["token"], "offset": 0, "data": b64(b"x")})
                finish = await call("files.upload", {"phase": "finish", "token": begin["token"]})
                self.assertTrue(finish["ok"])
                with self.assertRaises(ValueError):
                    await call("files.bogus", {})
                events = [(json.loads(line)["operation"], json.loads(line)["success"])
                          for line in (root / "audit.jsonl").read_text().splitlines()]
                self.assertIn(("files.save", True), events)
                self.assertIn(("files.save", False), events)
                self.assertIn(("files.upload", True), events)
                self.assertEqual([op for op, _ in events if op == "files.upload"], ["files.upload"])
                self.assertNotIn("files.list", [op for op, _ in events])
                self.assertNotIn("files.read", [op for op, _ in events])
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

class WebApiFilesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from haos_manager.webapi import WebAPI, COOKIE
        self.WebAPI = WebAPI
        self.COOKIE = COOKIE
        self.api = WebAPI({"version": 2, "listen": "all", "port": 58765})
        self.token, self.entry = self.api.sessions.create()

    def request(self, payload=None, csrf=True, content_type="application/json", chunks=None, length=None):
        from types import SimpleNamespace

        class Content:
            def iter_chunked(self, size):
                async def gen():
                    for chunk in (chunks if chunks is not None else [json.dumps(payload or {}).encode()]):
                        yield chunk
                return gen()

        headers = {"X-CSRF-Token": self.entry["csrf"] if csrf else "invalid"}
        return SimpleNamespace(cookies={self.COOKIE: self.token}, headers=headers,
                               content_type=content_type, content_length=length, content=Content())

    async def test_read_json_enforces_per_route_cap_and_object_shape(self):
        from haos_manager.webapi import FILE_BODY_LIMIT
        request = self.request({"a": 1}, length=7)
        self.assertEqual(await self.api.read_json(request, FILE_BODY_LIMIT), {"a": 1})
        with self.assertRaises(ValueError):
            await self.api.read_json(self.request({"a": 1}, length=FILE_BODY_LIMIT + 1), FILE_BODY_LIMIT)
        big = self.request(chunks=[b"x" * (FILE_BODY_LIMIT + 1)], length=None)
        with self.assertRaises(ValueError):
            await self.api.read_json(big, FILE_BODY_LIMIT)
        with self.assertRaises(ValueError):
            await self.api.read_json(self.request(chunks=[b"[1]"]), FILE_BODY_LIMIT)
        with self.assertRaises(ValueError):
            await self.api.read_json(self.request({"a": 1}, content_type="text/plain"), FILE_BODY_LIMIT)
        with self.assertRaises(ValueError):
            await self.api.read_json(self.request(chunks=[b"{bad"]), FILE_BODY_LIMIT)

    async def test_file_handler_requires_session_csrf_and_wraps_result(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        web = SimpleNamespace(json_response=lambda data, status=200: SimpleNamespace(data=data, status=status))
        self.api.read_json = AsyncMock(return_value={"root": "data", "path": ""})
        self.api.call = AsyncMock(return_value={"ok": True, "entries": []})
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            handler = self.api._file_handler("files.list")
            response = await handler(self.request())
            self.assertEqual(response.data, {"result": {"ok": True, "entries": []}})
            self.api.call.assert_awaited_with("files.list", {"root": "data", "path": ""})
            with self.assertRaises(ValueError):
                await handler(self.request(csrf=False))
            anonymous = self.request()
            anonymous.cookies = {}
            from haos_manager.webapi import AuthenticationRequired
            with self.assertRaises(AuthenticationRequired):
                await handler(anonymous)

    async def test_upload_allows_one_active_upload_per_session(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        web = SimpleNamespace(json_response=lambda data, status=200: SimpleNamespace(data=data, status=status))
        self.api.call = AsyncMock(return_value={"ok": True, "token": "tok"})
        payloads = [{"phase": "begin", "root": "data", "path": "a", "size": 1},
                    {"phase": "begin", "root": "data", "path": "b", "size": 1},
                    {"phase": "finish", "token": "tok"},
                    {"phase": "begin", "root": "data", "path": "c", "size": 1}]
        self.api.read_json = AsyncMock(side_effect=payloads)
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            await self.api.file_upload(self.request())
            self.assertIn(self.token, self.api.file_uploads)
            with self.assertRaises(ValueError):
                await self.api.file_upload(self.request())
            await self.api.file_upload(self.request())
            self.assertNotIn(self.token, self.api.file_uploads)
            await self.api.file_upload(self.request())
            self.assertIn(self.token, self.api.file_uploads)

    async def test_download_streams_with_headers_and_detects_truncation(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        streams = []

        class Stream:
            def __init__(self, headers):
                self.headers = headers
                self.prepared = False
                self.writes = []
                self.eof = False
                streams.append(self)

            async def prepare(self, request):
                self.prepared = True

            async def write(self, data):
                assert self.prepared, "write before prepare"
                self.writes.append(data)

            async def write_eof(self):
                self.eof = True

        web = SimpleNamespace(StreamResponse=lambda headers: Stream(headers),
                              json_response=lambda data, status=200: SimpleNamespace(data=data, status=status))
        self.api.read_json = AsyncMock(return_value={"root": "data", "path": "a.bin"})
        first = {"ok": True, "identity": {"dev": 1, "ino": 2, "size": 5, "mtime_ns": 3},
                 "size": 5, "data": b64(b"abc"), "eof": False}
        second = {"ok": True, "data": b64(b"de"), "eof": True}
        self.api.call = AsyncMock(side_effect=[first, second])
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            response = await self.api.file_download(self.request())
        self.assertIs(response, streams[0])
        self.assertEqual(response.writes, [b"abc", b"de"])
        self.assertTrue(response.eof)
        self.assertEqual(response.headers["Content-Length"], "5")
        self.assertIn('attachment; filename="a.bin"', response.headers["Content-Disposition"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("Content-Security-Policy", response.headers)
        self.assertEqual(self.api.call.await_args_list[1].args[1]["identity"], first["identity"])

        self.api.call = AsyncMock(return_value={"ok": False, "conflict": True, "reason": "changed"})
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            conflict = await self.api.file_download(self.request())
        self.assertEqual(conflict.data["result"]["conflict"], True)
        self.assertEqual(len(streams), 1)  # no stream prepared for a rejected first chunk

        self.api.call = AsyncMock(side_effect=[first, ValueError("broker lost")])
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            truncated = await self.api.file_download(self.request())
        self.assertEqual(truncated.writes, [b"abc"])
        self.assertTrue(truncated.eof)

        async def revoking(operation, params):
            if not params.get("offset"):
                self.api.sessions.revoke(self.token)
                return first
            return second

        self.api.call = AsyncMock(side_effect=revoking)
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            expired = await self.api.file_download(self.request())
        self.assertEqual(expired.writes, [b"abc"])
        self.assertTrue(expired.eof)

    async def test_file_routes_registered_without_raising_global_body_cap(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        application = Mock()
        web = SimpleNamespace(middleware=lambda handler: handler, Application=Mock(return_value=application),
                              json_response=Mock(), FileResponse=Mock())
        with patch.dict(sys.modules, {"aiohttp": SimpleNamespace(web=web)}):
            self.api.application()
        self.assertEqual(web.Application.call_args.kwargs["client_max_size"], 65536)
        posts = {call.args[0] for call in application.router.add_post.call_args_list}
        gets = {call.args[0] for call in application.router.add_get.call_args_list}
        self.assertTrue({"/api/files/list", "/api/files/read", "/api/files/save", "/api/files/upload",
                         "/api/files/download", "/api/files/mkdir", "/api/files/rename", "/api/files/delete"} <= posts)
        self.assertIn("/api/files/roots", gets)


class DemoFilesTests(unittest.TestCase):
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

    def raw(self, path, data):
        client = self.client_type("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request("POST", path, json.dumps(data),
                           {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765",
                            "Content-Type": "application/json", "X-CSRF-Token": self.csrf})
            response = client.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            client.close()

    def test_demo_file_routes_list_save_download_and_limits(self):
        code, roots = self.request("GET", "/api/files/roots")
        self.assertEqual(code, 200)
        self.assertTrue(any(r["id"] == "data" for r in roots["result"]["roots"]))
        code, listing = self.request("POST", "/api/files/list", {"root": "data", "path": ""})
        self.assertEqual(code, 200)
        self.assertIn("notes.txt", [e["name"] for e in listing["result"]["entries"]])
        code, read = self.request("POST", "/api/files/read", {"root": "data", "path": "notes.txt"})
        content = base64.b64decode(read["result"]["content"]) + b"demo\n"
        code, saved = self.request("POST", "/api/files/save", {"root": "data", "path": "notes.txt",
                                                               "content": b64(content), "expected_sha256": read["result"]["sha256"]})
        self.assertTrue(saved["result"]["ok"])
        status, headers, body = self.raw("/api/files/download", {"root": "data", "path": "notes.txt"})
        self.assertEqual(status, 200)
        self.assertEqual(body, content)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertEqual(headers.get("Content-Length"), str(len(content)))
        code, conflict = self.request("POST", "/api/files/save", {"root": "data", "path": "notes.txt",
                                                                  "content": b64(b"x"), "expected_sha256": read["result"]["sha256"]})
        self.assertTrue(conflict["result"]["conflict"])
        self.assertEqual(self.request("POST", "/api/files/list", {"root": "data", "path": ""},
                                      {"X-CSRF-Token": "invalid"})[0], 403)
        self.assertEqual(self.request("POST", "/api/files/bogus", {})[0], 400)
        oversized = "x" * (524288 + 1)
        self.assertEqual(self.request("POST", "/api/files/save", {"root": "data", "path": "notes.txt",
                                                                  "content": oversized})[0], 400)


class AuditFilesModuleTests(unittest.TestCase):
    def test_files_module_is_required_by_rootfs_audit(self):
        import importlib.util
        script = ROOT / ".github/scripts/audit-rock5b-manager.py"
        spec = importlib.util.spec_from_file_location("audit_manager_files", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIn("files.py", module.REQUIRED_MODULES)
        source = ROOT / "buildroot-external/package/haos-rock5b-manager/src/haos_manager/files.py"
        self.assertTrue(source.is_file())

class FrontendFilesTests(unittest.TestCase):
    def run_node(self, script):
        result = subprocess.run(["node", "-e", script,
                                 str(ROOT / "buildroot-external/package/haos-rock5b-manager/assets/app.js")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_file_helpers_transfer_contract_and_editor_conflict(self):
        self.run_node(r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const S = {
  authenticated: true, demo: true, csrf: 't', sessionGeneration: 0,
  files: { roots: [{ id: 'data', readonly: false, vfat: false }], rootsLoaded: true, root: 'data', path: '',
           entries: [], total: 0, nextCursor: null, showHidden: false, busy: false, error: '',
           editor: null, renaming: null, upload: null, message: '', messageKind: '' }
};
const MAX_TEXT = 262144;
const text = (v, f = 'N/A') => (v === null || v === undefined || v === '') ? f : String(v);
const obj = (v) => v && typeof v === 'object' && !Array.isArray(v) ? v : {};
const list = (v) => Array.isArray(v) ? v : [];
let apiOverride = null;
let saveResult = { ok: true };
let fetchResult = null;
const apiCalls = [];
async function api(path, method, payload) {
  apiCalls.push({ path, method, payload });
  if (apiOverride !== null) return apiOverride;
  if (path === '/api/files/upload') {
    const phase = payload.phase;
    if (phase === 'begin') return { result: { ok: true, token: 'tok', chunk_limit: 2 } };
    if (phase === 'chunk') return { result: { ok: true, offset: payload.offset + Math.min(2, 5 - payload.offset) } };
    if (phase === 'finish') return { result: { ok: true, sha256: 'x', size: 5 } };
  }
  if (path === '/api/files/list') return { result: { ok: true, entries: [], total: 0, next_cursor: null } };
  if (path === '/api/files/save') return { result: saveResult };
  return { result: { ok: true } };
}
const context = {
  S, MAX_TEXT, text, obj, list, api, apiCalls,
  confirmAction: async () => true, announce: () => {}, renderPage: () => {}, expireSession: () => {},
  location: { protocol: 'https:' },
  crypto: { subtle: { digest: async () => new Uint8Array([1, 2, 3]).buffer } },
  fetch: async () => fetchResult,
  Blob: class { constructor(parts) { this.parts = parts; } },
  URL: { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} },
  document: { body: { append() {} } },
  node: () => ({ href: '', download: '', click() {}, remove() {} }),
  setTimeout: () => 0,
  TextEncoder, TextDecoder, atob, btoa, Uint8Array, ArrayBuffer, Number, Array, JSON, Promise, Error, String, Math,
  get apiOverride() { return apiOverride; }, set apiOverride(v) { apiOverride = v; },
  get saveResult() { return saveResult; }, set saveResult(v) { saveResult = v; },
  get fetchResult() { return fetchResult; }, set fetchResult(v) { fetchResult = v; }
};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  const FILE_TRANSFER_LIMIT'), source.indexOf('  function renderFiles(')), context);
(async () => {
  const run = (code) => vm.runInContext(code, context);
  assert.equal(run('bytesLabel(0)'), '0 B');
  assert.equal(run('bytesLabel(2048)'), '2 KiB');
  assert.deepEqual(Array.from(run('b64ToBytes(bytesToB64(new Uint8Array([0,255,128,65])))')), [0, 255, 128, 65]);
  assert.equal(run("joinPath('a','b')"), 'a/b');
  assert.equal(run("joinPath('','b')"), 'b');

  context.apiOverride = {};
  await assert.rejects(() => run('fileRequest("list", {})'));
  context.apiOverride = null;

  apiCalls.length = 0;
  await run('filesUpload({ name: "big.bin", size: 9 * 1024 * 1024, arrayBuffer: async () => new ArrayBuffer(0) })');
  assert.match(S.files.message, /8 MiB/);
  assert.equal(apiCalls.length, 0);

  S.files.entries = [{ name: 'a.txt' }];
  await run('filesUpload({ name: "a.txt", size: 1, arrayBuffer: async () => new ArrayBuffer(0) })');
  assert.match(S.files.message, /已存在/);

  S.files.entries = [];
  await run('filesUpload({ name: "../x", size: 1, arrayBuffer: async () => new ArrayBuffer(0) })');
  assert.match(S.files.message, /无效/);

  S.files.message = ''; apiCalls.length = 0;
  await run('filesUpload({ name: "a.txt", size: 5, arrayBuffer: async () => new Uint8Array([104,101,108,108,111]).buffer })');
  assert.match(S.files.message, /已上传/);
  const chunks = apiCalls.filter((c) => c.payload && c.payload.phase === 'chunk').map((c) => c.payload.offset);
  assert.deepEqual(chunks, [0, 2, 4]);
  assert.ok(apiCalls.some((c) => c.payload && c.payload.phase === 'finish'));
  assert.equal(S.files.upload, null);

  context.saveResult = { ok: false, conflict: true, reason: '冲突' };
  S.files.editor = { root: 'data', path: 'a.txt', content: 'x', original: 'y', dirty: true, create: false,
                     editable: true, sha256: 's', mtime_ns: 1, size: 1, readOnlyView: false };
  S.files.message = '';
  await run('filesSave()');
  assert.equal(S.files.messageKind, 'danger');
  assert.ok(S.files.editor);

  context.fetchResult = { ok: true, status: 200, headers: { get: (k) => k === 'Content-Length' ? '5' : null },
                          body: { getReader: () => ({ read: async () => ({ done: true, value: new Uint8Array([1, 2, 3]) }) }) } };
  S.files.message = '';
  await run('filesDownload("data", "a.bin")');
  assert.match(S.files.message, /不完整/);
  console.log('FRONTEND-FILES-OK');
})().catch((error) => { console.error(error); process.exit(1); });
""")

    def test_files_page_registered_in_navigation_and_renderer(self):
        self.run_node(r"""
const fs = require('node:fs');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
assert.ok(source.includes("files: ['文件', '浏览与编辑宿主配置文件。']"));
assert.ok(source.includes('files: renderFiles'));
assert.ok(source.includes('function renderFiles(root)'));
assert.ok(!/innerHTML|eval\(|document\.write/.test(source.slice(source.indexOf('  const FILE_TRANSFER_LIMIT'), source.indexOf('  function renderOverview('))));
const html = fs.readFileSync(process.argv[1].replace('app.js', 'index.html'), 'utf8');
assert.ok(html.includes('href="#files" data-page="files"'));
""")