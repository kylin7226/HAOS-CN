"""Host file management: named roots, bounded transfers, no symlink traversal.

Production file IO runs only inside the root broker. Clients address files by
root id plus a relative path; absolute paths, '..', symlinks and special files
are rejected. Content crosses the broker protocol as base64 chunks.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import secrets
import stat
import threading
import time

from .host import Rejected, Store, fields, integer, readonly, text

TEXT_LIMIT = 256 * 1024
TRANSFER_LIMIT = 8 * 1024 * 1024
CHUNK_LIMIT = 256 * 1024
PAGE_LIMIT = 200
PATH_LIMIT = 4096
NAME_LIMIT = 255
TMP_PREFIX = ".haos-manager-tmp-"
PROTECTED = "/mnt/data/haos-manager"
UPLOAD_TTL = 120.0
MAX_UPLOADS = 2

ROOTS = {
    "data": {"path": "/mnt/data", "readonly": False,
             "description": "HA 数据、备份与加载项数据；持久化数据分区"},
    "overlay": {"path": "/mnt/overlay", "readonly": False,
                "description": "宿主持久化配置上层；/etc/default、/etc/dropbear、/root/.ssh 的持久修改在这里"},
    "boot": {"path": "/mnt/boot", "readonly": False, "vfat": True,
             "description": "引导分区（vfat）；写入可能影响启动，需额外确认"},
    "etc": {"path": "/etc", "readonly": True,
            "description": "live 只读视图；持久配置请编辑 overlay 对应路径"},
    "root": {"path": "/root", "readonly": True,
             "description": "live 只读视图；.ssh 持久修改请编辑 overlay 对应路径"},
}

FILE_OPERATIONS = frozenset((
    "files.roots", "files.list", "files.read", "files.save", "files.upload",
    "files.download", "files.mkdir", "files.rename", "files.delete",
))
FILE_MUTATIONS = frozenset((
    "files.save", "files.upload", "files.mkdir", "files.rename", "files.delete",
))


def b64decode(value, limit):
    if not isinstance(value, str) or len(value) > ((limit + 2) // 3) * 4 + 4:
        raise Rejected("invalid base64 payload")
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise Rejected("invalid base64 payload") from exc
    if len(data) > limit:
        raise Rejected("payload too large")
    return data


def b64encode(data):
    return base64.b64encode(data).decode("ascii")


def check_text_payload(data):
    if len(data) > TEXT_LIMIT:
        raise Rejected("text file too large")
    if b"\x00" in data:
        raise Rejected("binary file is not editable")
    try:
        data.decode("utf-8")
    except UnicodeError as exc:
        raise Rejected("file is not valid UTF-8 text") from exc


def newline_style(data):
    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    if crlf and lf:
        return "mixed"
    return "crlf" if crlf else "lf"


class Files:
    """Public API: Files(state_dir, fixture=False); handle(operation, params)."""

    def __init__(self, state_dir, fixture=False, store=None, roots=None):
        self.fixture = fixture
        self.roots = {key: dict(value) for key, value in (roots or ROOTS).items()}
        self.store = store if store is not None else Store(state_dir, fixture)
        self.lock = threading.RLock()
        self.uploads = {}
        self.clock = time.monotonic
        if fixture:
            self.tree = _fixture_tree()
            self._fx_time = 1_700_000_100_000_000_000
            self._fx_ino = 1000
            self._stale_pending = False
        else:
            self._stale_pending = True

    def _fx_next_ino(self):
        self._fx_ino += 1
        return self._fx_ino

    # -- path safety -----------------------------------------------------

    def _root(self, root):
        text(root, r"[a-z]+", 16)
        if root not in self.roots:
            raise Rejected("unknown root")
        return self.roots[root]

    def _parts(self, path):
        if not isinstance(path, str) or len(path) > PATH_LIMIT or "\x00" in path:
            raise Rejected("invalid path")
        if path == "":
            return []
        if path.startswith("/"):
            raise Rejected("absolute path not allowed")
        parts = path.split("/")
        for part in parts:
            if part in ("", ".", "..") or len(part) > NAME_LIMIT or any(ord(ch) < 32 for ch in part):
                raise Rejected("invalid path component")
        return parts

    def _absolute(self, info, parts):
        base = info["path"].rstrip("/")
        return base + "/" + "/".join(parts) if parts else base

    def _check_protected(self, info, parts):
        absolute = self._absolute(info, parts)
        if absolute == PROTECTED or absolute.startswith(PROTECTED + "/"):
            raise Rejected("protected manager directory")

    def _writable(self, info, confirm=False):
        if info["readonly"]:
            return readonly("该 root 只读；持久配置请编辑 overlay 对应路径")
        if info.get("vfat") and confirm is not True:
            return readonly("boot 分区写入需要明确确认")
        return None

    def _open_root_fd(self, info):
        try:
            return os.open(info["path"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            raise Rejected("root directory unavailable") from exc

    def _walk_fd(self, fd, parts):
        for part in parts:
            try:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as exc:
                os.close(fd)
                raise Rejected("path component unavailable or not a directory") from exc
            os.close(fd)
            fd = nxt
        return fd

    def _open_dir(self, root, path):
        info = self._root(root)
        parts = self._parts(path)
        self._check_protected(info, parts)
        return self._walk_fd(self._open_root_fd(info), parts)

    def _open_parent(self, root, path):
        info = self._root(root)
        parts = self._parts(path)
        if not parts:
            raise Rejected("path must name an entry")
        self._check_protected(info, parts)
        parent = self._walk_fd(self._open_root_fd(info), parts[:-1])
        return info, parent, parts[-1]

    def _lstat(self, parent, name):
        try:
            return os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise Rejected("entry unavailable") from exc

    def _regular(self, parent, name):
        st = self._lstat(parent, name)
        if st is None:
            raise Rejected("entry does not exist")
        if stat.S_ISLNK(st.st_mode):
            raise Rejected("symlinks are not supported")
        if not stat.S_ISREG(st.st_mode):
            raise Rejected("only regular files are supported")
        return st

    def _new_temp(self, parent):
        name = TMP_PREFIX + secrets.token_hex(8)
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=parent)
        return fd, name

    def _commit(self, parent, name, fd, tmp_name, mode, uid, gid, vfat):
        try:
            os.fsync(fd)
            if not vfat:
                os.fchmod(fd, mode & ~0o6000)
                os.fchown(fd, uid, gid)
            os.close(fd)
            fd = -1
            os.replace(tmp_name, name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
        finally:
            if fd >= 0:
                os.close(fd)
            try:
                os.unlink(tmp_name, dir_fd=parent)
            except OSError:
                pass

    def _fsync_dir(self, fd):
        try:
            os.fsync(fd)
        except OSError:
            pass

    # -- dispatch --------------------------------------------------------

    def handle(self, operation, params):
        with self.lock:
            if self._stale_pending:
                self._stale_pending = False
                self._cleanup_stale_uploads()
            self._expire_uploads()
            if operation == "files.roots":
                fields(params, set())
                return self._roots()
            if operation == "files.list":
                fields(params, {"root", "path", "cursor", "limit", "show_hidden"}, {"root", "path"})
                return self._list(params)
            if operation == "files.read":
                fields(params, {"root", "path"}, {"root", "path"})
                return self._read(params)
            if operation == "files.save":
                fields(params, {"root", "path", "content", "expected_sha256", "expected_mtime_ns",
                                "create", "confirm"}, {"root", "path", "content"})
                return self._save(params)
            if operation == "files.upload":
                fields(params, {"phase", "root", "path", "size", "sha256", "overwrite",
                                "expected_sha256", "expected_mtime_ns", "confirm",
                                "token", "offset", "data"}, {"phase"})
                return self._upload(params)
            if operation == "files.download":
                fields(params, {"root", "path", "offset", "limit", "identity"}, {"root", "path"})
                return self._download(params)
            if operation == "files.mkdir":
                fields(params, {"root", "path", "confirm"}, {"root", "path"})
                return self._mkdir(params)
            if operation == "files.rename":
                fields(params, {"root", "path", "new_path", "confirm"}, {"root", "path", "new_path"})
                return self._rename(params)
            if operation == "files.delete":
                fields(params, {"root", "path", "confirm"}, {"root", "path", "confirm"})
                return self._delete(params)
            return readonly("unsupported file operation")

    def _roots(self):
        return {"ok": True, "roots": [
            {"id": key, "path": info["path"], "readonly": info["readonly"],
             "vfat": bool(info.get("vfat")), "description": info["description"]}
            for key, info in self.roots.items()]}

    def _list(self, params):
        if self.fixture:
            return self._fx_list(params)
        root, path = params["root"], params["path"]
        cursor = integer(params.get("cursor", 0), 0, 2**31 - 1)
        limit = integer(params.get("limit", PAGE_LIMIT), 1, PAGE_LIMIT)
        show_hidden = params.get("show_hidden", False)
        if type(show_hidden) is not bool:
            raise Rejected("show_hidden must be a boolean")
        fd = self._open_dir(root, path)
        try:
            entries = []
            with os.scandir(fd) as scan:
                for entry in scan:
                    name = entry.name
                    if name.startswith(TMP_PREFIX):
                        continue
                    if not show_hidden and name.startswith("."):
                        continue
                    if root == "data" and path == "" and name == "haos-manager":
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(st.st_mode):
                        kind = "symlink"
                        try:
                            target = os.readlink(name, dir_fd=fd)[:NAME_LIMIT]
                        except OSError:
                            target = ""
                    elif stat.S_ISDIR(st.st_mode):
                        kind, target = "dir", ""
                    elif stat.S_ISREG(st.st_mode):
                        kind, target = "file", ""
                    else:
                        kind, target = "other", ""
                    entries.append({"name": name, "type": kind, "size": st.st_size,
                                    "mtime_ns": st.st_mtime_ns, "mode": stat.S_IMODE(st.st_mode),
                                    "uid": st.st_uid, "gid": st.st_gid, "nlink": st.st_nlink,
                                    "target": target})
            entries.sort(key=lambda item: (item["type"] != "dir", item["name"].lower(), item["name"]))
            page = entries[cursor:cursor + limit]
            return {"ok": True, "root": root, "path": path, "entries": page,
                    "total": len(entries), "cursor": cursor,
                    "next_cursor": cursor + len(page) if cursor + len(page) < len(entries) else None}
        finally:
            os.close(fd)

    # -- read / save / download (production) -----------------------------

    def _read(self, params):
        if self.fixture:
            return self._fx_read(params)
        info, parent, name = self._open_parent(params["root"], params["path"])
        try:
            st = self._regular(parent, name)
            meta = {"root": params["root"], "path": params["path"], "size": st.st_size,
                    "mtime_ns": st.st_mtime_ns, "mode": stat.S_IMODE(st.st_mode),
                    "uid": st.st_uid, "gid": st.st_gid, "nlink": st.st_nlink,
                    "readonly": info["readonly"], "editable": not info["readonly"] and st.st_nlink == 1}
            if st.st_size > TEXT_LIMIT:
                return {"ok": True, "text": False, "reason": "文件超过文本编辑上限，仅可下载", **meta}
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                chunks, remaining = [], TEXT_LIMIT + 1
                while remaining:
                    part = os.read(fd, remaining)
                    if not part:
                        break
                    chunks.append(part)
                    remaining -= len(part)
                data = b"".join(chunks)
            finally:
                os.close(fd)
            if len(data) != st.st_size:
                return {"ok": False, "conflict": True, "reason": "文件在读取期间发生变化；请重新加载"}
            if b"\x00" in data:
                return {"ok": True, "text": False, "reason": "二进制文件不可编辑，仅可下载", **meta}
            try:
                data.decode("utf-8")
            except UnicodeError:
                return {"ok": True, "text": False, "reason": "文件不是有效 UTF-8 文本，仅可下载", **meta}
            digest = hashlib.sha256(data).hexdigest()
            return {"ok": True, "text": True, "content": b64encode(data), "sha256": digest,
                    "newline": newline_style(data), "bom": data.startswith(b"\xef\xbb\xbf"), **meta}
        finally:
            os.close(parent)

    def _current_digest(self, parent, name, st):
        if st.st_size > TEXT_LIMIT:
            return None
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            chunks, remaining = [], TEXT_LIMIT + 1
            while remaining:
                part = os.read(fd, remaining)
                if not part:
                    break
                chunks.append(part)
                remaining -= len(part)
        finally:
            os.close(fd)
        data = b"".join(chunks)
        if len(data) != st.st_size:
            return None
        return hashlib.sha256(data).hexdigest()

    def _save(self, params):
        if self.fixture:
            return self._fx_save(params)
        info, parent, name = self._open_parent(params["root"], params["path"])
        try:
            blocked = self._writable(info, params.get("confirm", False))
            if blocked:
                return blocked
            data = b64decode(params["content"], TEXT_LIMIT)
            check_text_payload(data)
            create = params.get("create", False)
            if type(create) is not bool:
                raise Rejected("create must be a boolean")
            st = self._lstat(parent, name)
            if create:
                if st is not None:
                    raise Rejected("target already exists; create refuses overwrite")
                mode, uid, gid = 0o644, os.geteuid(), os.getegid()
            else:
                if st is None:
                    raise Rejected("entry does not exist; use create for new files")
                if stat.S_ISLNK(st.st_mode):
                    raise Rejected("symlinks are not supported")
                if not stat.S_ISREG(st.st_mode):
                    raise Rejected("only regular files are supported")
                if st.st_nlink > 1:
                    raise Rejected("hard-linked files are not editable")
                expected = params.get("expected_sha256")
                text(expected, r"[0-9a-f]{64}", 64)
                current = self._current_digest(parent, name, st)
                expected_mtime = params.get("expected_mtime_ns")
                if expected_mtime is not None:
                    integer(expected_mtime, 0, 2**63 - 1)
                if current != expected or (expected_mtime is not None and st.st_mtime_ns != expected_mtime):
                    return {"ok": False, "conflict": True,
                            "reason": "文件已被其他进程修改；请重新加载后再保存，未覆盖"}
                mode, uid, gid = stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid
            fd, tmp_name = self._new_temp(parent)
            try:
                view = memoryview(data)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                self._commit(parent, name, fd, tmp_name, mode, uid, gid, bool(info.get("vfat")))
            except OSError:
                try:
                    os.unlink(tmp_name, dir_fd=parent)
                except OSError:
                    pass
                raise
            st = self._lstat(parent, name)
            return {"ok": True, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                    "mtime_ns": st.st_mtime_ns if st else None}
        finally:
            os.close(parent)

    def _download(self, params):
        if self.fixture:
            return self._fx_download(params)
        info, parent, name = self._open_parent(params["root"], params["path"])
        try:
            st = self._regular(parent, name)
            if st.st_size > TRANSFER_LIMIT:
                raise Rejected("file exceeds the web transfer limit; use the terminal")
            offset = integer(params.get("offset", 0), 0, max(0, st.st_size))
            limit = integer(params.get("limit", CHUNK_LIMIT), 1, CHUNK_LIMIT)
            identity = {"dev": st.st_dev, "ino": st.st_ino, "size": st.st_size, "mtime_ns": st.st_mtime_ns}
            expected = params.get("identity")
            if expected is not None:
                if type(expected) is not dict or any(expected.get(key) != value for key, value in identity.items()):
                    return {"ok": False, "conflict": True, "reason": "文件在下载期间发生变化；已中断，未拼接不同版本"}
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                data = os.pread(fd, min(limit, st.st_size - offset), offset)
            finally:
                os.close(fd)
            return {"ok": True, "identity": identity, "size": st.st_size, "offset": offset,
                    "data": b64encode(data), "eof": offset + len(data) >= st.st_size}
        finally:
            os.close(parent)

    # -- chunked upload (production) -------------------------------------

    def _persist_uploads(self):
        self.store.write("uploads.json", {"version": 1, "uploads": [
            {"root": rec["root"], "path": rec["path"], "tmp_name": rec["tmp_name"]}
            for rec in self.uploads.values() if "tmp_name" in rec]})

    def _cleanup_upload(self, token):
        record = self.uploads.pop(token, None)
        if not record:
            return
        if "tmp_name" in record:
            try:
                if record.get("fd", -1) >= 0:
                    os.close(record["fd"])
            except OSError:
                pass
            try:
                os.unlink(record["tmp_name"], dir_fd=record["parent_fd"])
            except OSError:
                pass
            try:
                os.close(record["parent_fd"])
            except OSError:
                pass
        self._persist_uploads()

    def _expire_uploads(self):
        now = self.clock()
        for token in [key for key, rec in self.uploads.items() if rec["expires"] <= now]:
            self._cleanup_upload(token)

    def _cleanup_stale_uploads(self):
        record = self.store.read("uploads.json", {"version": 1, "uploads": []})
        if type(record) is not dict or record.get("version") != 1 or type(record.get("uploads")) is not list:
            record = {"version": 1, "uploads": []}
        for item in record["uploads"][:64]:
            if type(item) is not dict:
                continue
            try:
                info, parent, name = self._open_parent(item.get("root"), item.get("path"))
            except (Rejected, OSError, TypeError):
                continue
            try:
                tmp_name = item.get("tmp_name")
                if not isinstance(tmp_name, str) or not tmp_name.startswith(TMP_PREFIX):
                    continue
                st = self._lstat(parent, tmp_name)
                if st is not None and stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid():
                    os.unlink(tmp_name, dir_fd=parent)
            except OSError:
                pass
            finally:
                os.close(parent)
        self.store.write("uploads.json", {"version": 1, "uploads": []})

    def _upload(self, params):
        if self.fixture:
            return self._fx_upload(params)
        phase = params["phase"]
        text(phase, r"[a-z]+", 16)
        if phase == "begin":
            return self._upload_begin(params)
        token = params.get("token")
        text(token, r"[A-Za-z0-9_-]{1,64}", 64)
        record = self.uploads.get(token)
        if record is None:
            raise Rejected("upload token invalid or expired")
        if phase == "chunk":
            offset = integer(params.get("offset"), 0, TRANSFER_LIMIT)
            if offset != record["offset"]:
                raise Rejected("upload offset mismatch; restart the upload")
            data = b64decode(params.get("data"), CHUNK_LIMIT)
            if record["offset"] + len(data) > record["size"]:
                raise Rejected("upload exceeds declared size")
            view = memoryview(data)
            while view:
                written = os.write(record["fd"], view)
                view = view[written:]
            record["hash"].update(data)
            record["offset"] += len(data)
            return {"ok": True, "offset": record["offset"]}
        if phase == "finish":
            return self._upload_finish(token, record)
        if phase == "abort":
            self._cleanup_upload(token)
            return {"ok": True, "aborted": True}
        raise Rejected("unsupported upload phase")

    def _upload_begin(self, params):
        for key in ("root", "path", "size"):
            if key not in params:
                raise Rejected("missing upload field")
        info, parent, name = self._open_parent(params["root"], params["path"])
        try:
            blocked = self._writable(info, params.get("confirm", False))
            if blocked:
                return blocked
            size = integer(params["size"], 0, TRANSFER_LIMIT)
            expected_sha = params.get("sha256")
            if expected_sha is not None:
                text(expected_sha, r"[0-9a-f]{64}", 64)
            overwrite = params.get("overwrite", False)
            if type(overwrite) is not bool:
                raise Rejected("overwrite must be a boolean")
            st = self._lstat(parent, name)
            if st is None:
                create = True
                mode, uid, gid = 0o644, os.geteuid(), os.getegid()
            else:
                if stat.S_ISLNK(st.st_mode):
                    raise Rejected("symlinks are not supported")
                if not stat.S_ISREG(st.st_mode):
                    raise Rejected("only regular files are supported")
                if st.st_nlink > 1:
                    raise Rejected("hard-linked files are not editable")
                if not overwrite:
                    raise Rejected("target exists; overwrite requires explicit confirmation")
                if params.get("confirm") is not True:
                    return readonly("覆盖已有文件需要明确确认")
                expected = params.get("expected_sha256")
                text(expected, r"[0-9a-f]{64}", 64)
                current = self._current_digest(parent, name, st)
                expected_mtime = params.get("expected_mtime_ns")
                if expected_mtime is not None:
                    integer(expected_mtime, 0, 2**63 - 1)
                if current != expected or (expected_mtime is not None and st.st_mtime_ns != expected_mtime):
                    return {"ok": False, "conflict": True, "reason": "文件已被其他进程修改；请重新加载后再上传"}
                create = False
                mode, uid, gid = stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid
            if len(self.uploads) >= MAX_UPLOADS:
                raise Rejected("upload slots exhausted")
            fd, tmp_name = self._new_temp(parent)
            token = secrets.token_urlsafe(24)
            self.uploads[token] = {
                "root": params["root"], "path": params["path"], "name": name,
                "fd": fd, "parent_fd": parent, "tmp_name": tmp_name,
                "size": size, "sha256": expected_sha, "offset": 0, "hash": hashlib.sha256(),
                "create": create, "mode": mode, "uid": uid, "gid": gid,
                "vfat": bool(info.get("vfat")), "expected_sha256": params.get("expected_sha256"),
                "expected_mtime_ns": params.get("expected_mtime_ns"),
                "expires": self.clock() + UPLOAD_TTL,
            }
            parent = -1  # ownership transferred to the upload record
            self._persist_uploads()
            return {"ok": True, "token": token, "chunk_limit": CHUNK_LIMIT}
        finally:
            if parent >= 0:
                os.close(parent)

    def _upload_finish(self, token, record):
        if record["offset"] != record["size"]:
            raise Rejected("upload incomplete")
        if record["sha256"] and record["hash"].hexdigest() != record["sha256"]:
            self._cleanup_upload(token)
            raise Rejected("upload checksum mismatch")
        parent, name = record["parent_fd"], record["name"]
        st = self._lstat(parent, name)
        if record["create"]:
            if st is not None:
                self._cleanup_upload(token)
                raise Rejected("target appeared during upload; refused overwrite")
        else:
            if st is None or stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                self._cleanup_upload(token)
                raise Rejected("target changed during upload; refused overwrite")
            current = self._current_digest(parent, name, st)
            if current != record["expected_sha256"] or (
                    record["expected_mtime_ns"] is not None and st.st_mtime_ns != record["expected_mtime_ns"]):
                self._cleanup_upload(token)
                return {"ok": False, "conflict": True, "reason": "文件已被其他进程修改；未覆盖"}
        digest = record["hash"].hexdigest()
        self._commit(parent, name, record["fd"], record["tmp_name"],
                     record["mode"], record["uid"], record["gid"], record["vfat"])
        record["fd"] = -1
        st = self._lstat(parent, name)
        mtime = st.st_mtime_ns if st else None
        self._cleanup_upload(token)
        return {"ok": True, "sha256": digest, "size": record["size"], "mtime_ns": mtime}

    # -- mkdir / rename / delete (production) ----------------------------

    def _mkdir(self, params):
        if self.fixture:
            return self._fx_mkdir(params)
        info, parent, name = self._open_parent(params["root"], params["path"])
        try:
            blocked = self._writable(info, params.get("confirm", False))
            if blocked:
                return blocked
            if self._lstat(parent, name) is not None:
                raise Rejected("target already exists")
            os.mkdir(name, 0o755, dir_fd=parent)
            self._fsync_dir(parent)
            return {"ok": True}
        finally:
            os.close(parent)

    def _rename(self, params):
        if self.fixture:
            return self._fx_rename(params)
        info, src_parent, src_name = self._open_parent(params["root"], params["path"])
        dst_parent = None
        try:
            blocked = self._writable(info, params.get("confirm", False))
            if blocked:
                return blocked
            dst_parts = self._parts(params["new_path"])
            if not dst_parts:
                raise Rejected("new_path must name an entry")
            self._check_protected(info, dst_parts)
            dst_parent = self._walk_fd(self._open_root_fd(info), dst_parts[:-1])
            dst_name = dst_parts[-1]
            st = self._lstat(src_parent, src_name)
            if st is None:
                raise Rejected("source does not exist")
            if stat.S_ISLNK(st.st_mode) or not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                raise Rejected("only regular files and directories can be renamed")
            if self._lstat(dst_parent, dst_name) is not None:
                raise Rejected("destination already exists; rename refuses overwrite")
            os.rename(src_name, dst_name, src_dir_fd=src_parent, dst_dir_fd=dst_parent)
            self._fsync_dir(src_parent)
            self._fsync_dir(dst_parent)
            return {"ok": True}
        finally:
            os.close(src_parent)
            if dst_parent is not None:
                os.close(dst_parent)

    def _delete(self, params):
        if self.fixture:
            return self._fx_delete(params)
        info, parent, name = self._open_parent(params["root"], params["path"])
        try:
            blocked = self._writable(info, params.get("confirm", False))
            if blocked:
                return blocked
            if params.get("confirm") is not True:
                return readonly("删除需要明确确认")
            st = self._lstat(parent, name)
            if st is None:
                raise Rejected("entry does not exist")
            if stat.S_ISLNK(st.st_mode):
                raise Rejected("symlinks are not supported")
            if stat.S_ISREG(st.st_mode):
                os.unlink(name, dir_fd=parent)
            elif stat.S_ISDIR(st.st_mode):
                child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                try:
                    with os.scandir(child_fd) as scan:
                        if any(True for _ in scan):
                            raise Rejected("directory is not empty; recursive delete is not supported")
                finally:
                    os.close(child_fd)
                os.rmdir(name, dir_fd=parent)
            else:
                raise Rejected("only regular files and empty directories can be deleted")
            self._fsync_dir(parent)
            return {"ok": True}
        finally:
            os.close(parent)

    # -- fixture (in-memory demo tree) -------------------------------------

    def _fx_walk(self, root, path):
        info = self._root(root)
        parts = self._parts(path)
        self._check_protected(info, parts)
        node = self.tree[root]
        for part in parts:
            if node["type"] == "symlink":
                raise Rejected("symlinks are not supported")
            if node["type"] != "dir" or part not in node["children"]:
                raise Rejected("path component unavailable or not a directory")
            node = node["children"][part]
        return info, node

    def _fx_parent(self, root, path):
        info = self._root(root)
        parts = self._parts(path)
        if not parts:
            raise Rejected("path must name an entry")
        self._check_protected(info, parts)
        _, parent = self._fx_walk(root, "/".join(parts[:-1]))
        if parent["type"] != "dir":
            raise Rejected("path component unavailable or not a directory")
        return info, parent, parts[-1]

    def _fx_touch(self, node):
        self._fx_time += 1_000_000
        node["mtime_ns"] = self._fx_time
        return node["mtime_ns"]

    def _fx_meta(self, info, node, root, path):
        return {"root": root, "path": path, "size": len(node.get("data", b"")),
                "mtime_ns": node["mtime_ns"], "mode": node.get("mode", 0o755),
                "uid": 0, "gid": 0, "nlink": 1, "readonly": info["readonly"]}

    def _fx_list(self, params):
        root, path = params["root"], params["path"]
        cursor = integer(params.get("cursor", 0), 0, 2**31 - 1)
        limit = integer(params.get("limit", PAGE_LIMIT), 1, PAGE_LIMIT)
        show_hidden = params.get("show_hidden", False)
        if type(show_hidden) is not bool:
            raise Rejected("show_hidden must be a boolean")
        _, node = self._fx_walk(root, path)
        if node["type"] != "dir":
            raise Rejected("path component unavailable or not a directory")
        entries = []
        for name, child in node["children"].items():
            if name.startswith(TMP_PREFIX):
                continue
            if not show_hidden and name.startswith("."):
                continue
            if root == "data" and path == "" and name == "haos-manager":
                continue
            kind = child["type"]
            entries.append({"name": name, "type": kind if kind in ("dir", "file", "symlink") else "other",
                            "size": len(child.get("data", b"")), "mtime_ns": child["mtime_ns"],
                            "mode": child.get("mode", 0o755), "uid": 0, "gid": 0, "nlink": 1,
                            "target": child.get("target", "") if kind == "symlink" else ""})
        entries.sort(key=lambda item: (item["type"] != "dir", item["name"].lower(), item["name"]))
        page = entries[cursor:cursor + limit]
        return {"ok": True, "root": root, "path": path, "entries": page,
                "total": len(entries), "cursor": cursor,
                "next_cursor": cursor + len(page) if cursor + len(page) < len(entries) else None}

    def _fx_read(self, params):
        info, node = self._fx_walk(params["root"], params["path"])
        if node["type"] != "file":
            raise Rejected("only regular files are supported")
        meta = self._fx_meta(info, node, params["root"], params["path"])
        meta["editable"] = not info["readonly"]
        data = node["data"]
        if len(data) > TEXT_LIMIT:
            return {"ok": True, "text": False, "reason": "文件超过文本编辑上限，仅可下载", **meta}
        if b"\x00" in data:
            return {"ok": True, "text": False, "reason": "二进制文件不可编辑，仅可下载", **meta}
        try:
            data.decode("utf-8")
        except UnicodeError:
            return {"ok": True, "text": False, "reason": "文件不是有效 UTF-8 文本，仅可下载", **meta}
        return {"ok": True, "text": True, "content": b64encode(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "newline": newline_style(data), "bom": data.startswith(b"\xef\xbb\xbf"), **meta}

    def _fx_save(self, params):
        info, parent, name = self._fx_parent(params["root"], params["path"])
        blocked = self._writable(info, params.get("confirm", False))
        if blocked:
            return blocked
        data = b64decode(params["content"], TEXT_LIMIT)
        check_text_payload(data)
        create = params.get("create", False)
        if type(create) is not bool:
            raise Rejected("create must be a boolean")
        node = parent["children"].get(name)
        if create:
            if node is not None:
                raise Rejected("target already exists; create refuses overwrite")
            node = {"type": "file", "data": b"", "mode": 0o644, "mtime_ns": self._fx_time,
                    "ino": self._fx_next_ino()}
            parent["children"][name] = node
        else:
            if node is None:
                raise Rejected("entry does not exist; use create for new files")
            if node["type"] != "file":
                raise Rejected("only regular files are supported")
            expected = params.get("expected_sha256")
            text(expected, r"[0-9a-f]{64}", 64)
            expected_mtime = params.get("expected_mtime_ns")
            if expected_mtime is not None:
                integer(expected_mtime, 0, 2**63 - 1)
            if hashlib.sha256(node["data"]).hexdigest() != expected or (
                    expected_mtime is not None and node["mtime_ns"] != expected_mtime):
                return {"ok": False, "conflict": True,
                        "reason": "文件已被其他进程修改；请重新加载后再保存，未覆盖"}
        node["data"] = data
        mtime = self._fx_touch(node)
        return {"ok": True, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "mtime_ns": mtime}

    def _fx_identity(self, node):
        return {"dev": 0, "ino": node["ino"], "size": len(node["data"]), "mtime_ns": node["mtime_ns"]}

    def _fx_download(self, params):
        _, node = self._fx_walk(params["root"], params["path"])
        if node["type"] != "file":
            raise Rejected("only regular files are supported")
        data = node["data"]
        if len(data) > TRANSFER_LIMIT:
            raise Rejected("file exceeds the web transfer limit; use the terminal")
        offset = integer(params.get("offset", 0), 0, len(data))
        limit = integer(params.get("limit", CHUNK_LIMIT), 1, CHUNK_LIMIT)
        identity = self._fx_identity(node)
        expected = params.get("identity")
        if expected is not None:
            if type(expected) is not dict or any(expected.get(key) != value for key, value in identity.items()):
                return {"ok": False, "conflict": True, "reason": "文件在下载期间发生变化；已中断，未拼接不同版本"}
        chunk = data[offset:offset + limit]
        return {"ok": True, "identity": identity, "size": len(data), "offset": offset,
                "data": b64encode(chunk), "eof": offset + len(chunk) >= len(data)}

    def _fx_upload(self, params):
        phase = params["phase"]
        text(phase, r"[a-z]+", 16)
        if phase == "begin":
            for key in ("root", "path", "size"):
                if key not in params:
                    raise Rejected("missing upload field")
            info, parent, name = self._fx_parent(params["root"], params["path"])
            blocked = self._writable(info, params.get("confirm", False))
            if blocked:
                return blocked
            size = integer(params["size"], 0, TRANSFER_LIMIT)
            expected_sha = params.get("sha256")
            if expected_sha is not None:
                text(expected_sha, r"[0-9a-f]{64}", 64)
            overwrite = params.get("overwrite", False)
            if type(overwrite) is not bool:
                raise Rejected("overwrite must be a boolean")
            node = parent["children"].get(name)
            if node is None:
                create, mode = True, 0o644
            else:
                if node["type"] != "file":
                    raise Rejected("only regular files are supported")
                if not overwrite:
                    raise Rejected("target exists; overwrite requires explicit confirmation")
                if params.get("confirm") is not True:
                    return readonly("覆盖已有文件需要明确确认")
                expected = params.get("expected_sha256")
                text(expected, r"[0-9a-f]{64}", 64)
                expected_mtime = params.get("expected_mtime_ns")
                if expected_mtime is not None:
                    integer(expected_mtime, 0, 2**63 - 1)
                if hashlib.sha256(node["data"]).hexdigest() != expected or (
                        expected_mtime is not None and node["mtime_ns"] != expected_mtime):
                    return {"ok": False, "conflict": True, "reason": "文件已被其他进程修改；请重新加载后再上传"}
                create, mode = False, node.get("mode", 0o644)
            if len(self.uploads) >= MAX_UPLOADS:
                raise Rejected("upload slots exhausted")
            token = secrets.token_urlsafe(24)
            self.uploads[token] = {
                "root": params["root"], "path": params["path"], "name": name,
                "size": size, "sha256": expected_sha, "offset": 0, "hash": hashlib.sha256(),
                "buffer": bytearray(), "create": create, "mode": mode,
                "expected_sha256": params.get("expected_sha256"),
                "expected_mtime_ns": params.get("expected_mtime_ns"),
                "expires": self.clock() + UPLOAD_TTL,
            }
            return {"ok": True, "token": token, "chunk_limit": CHUNK_LIMIT}
        token = params.get("token")
        text(token, r"[A-Za-z0-9_-]{1,64}", 64)
        record = self.uploads.get(token)
        if record is None:
            raise Rejected("upload token invalid or expired")
        if phase == "chunk":
            offset = integer(params.get("offset"), 0, TRANSFER_LIMIT)
            if offset != record["offset"]:
                raise Rejected("upload offset mismatch; restart the upload")
            data = b64decode(params.get("data"), CHUNK_LIMIT)
            if record["offset"] + len(data) > record["size"]:
                raise Rejected("upload exceeds declared size")
            record["buffer"].extend(data)
            record["hash"].update(data)
            record["offset"] += len(data)
            return {"ok": True, "offset": record["offset"]}
        if phase == "finish":
            if record["offset"] != record["size"]:
                raise Rejected("upload incomplete")
            if record["sha256"] and record["hash"].hexdigest() != record["sha256"]:
                self.uploads.pop(token, None)
                raise Rejected("upload checksum mismatch")
            _, parent, name = self._fx_parent(record["root"], record["path"])
            node = parent["children"].get(name)
            if record["create"]:
                if node is not None:
                    self.uploads.pop(token, None)
                    raise Rejected("target appeared during upload; refused overwrite")
                node = {"type": "file", "data": b"", "mode": record["mode"],
                        "mtime_ns": self._fx_time, "ino": self._fx_next_ino()}
                parent["children"][name] = node
            else:
                if node is None or node["type"] != "file":
                    self.uploads.pop(token, None)
                    raise Rejected("target changed during upload; refused overwrite")
                if hashlib.sha256(node["data"]).hexdigest() != record["expected_sha256"] or (
                        record["expected_mtime_ns"] is not None and node["mtime_ns"] != record["expected_mtime_ns"]):
                    self.uploads.pop(token, None)
                    return {"ok": False, "conflict": True, "reason": "文件已被其他进程修改；未覆盖"}
            node["data"] = bytes(record["buffer"])
            mtime = self._fx_touch(node)
            self.uploads.pop(token, None)
            return {"ok": True, "sha256": record["hash"].hexdigest(), "size": record["size"], "mtime_ns": mtime}
        if phase == "abort":
            self.uploads.pop(token, None)
            return {"ok": True, "aborted": True}
        raise Rejected("unsupported upload phase")

    def _fx_mkdir(self, params):
        info, parent, name = self._fx_parent(params["root"], params["path"])
        blocked = self._writable(info, params.get("confirm", False))
        if blocked:
            return blocked
        if name in parent["children"]:
            raise Rejected("target already exists")
        parent["children"][name] = {"type": "dir", "children": {}, "mode": 0o755,
                                    "mtime_ns": self._fx_time}
        return {"ok": True}

    def _fx_rename(self, params):
        info, src_parent, src_name = self._fx_parent(params["root"], params["path"])
        blocked = self._writable(info, params.get("confirm", False))
        if blocked:
            return blocked
        dst_parts = self._parts(params["new_path"])
        if not dst_parts:
            raise Rejected("new_path must name an entry")
        self._check_protected(info, dst_parts)
        _, dst_parent = self._fx_walk(params["root"], "/".join(dst_parts[:-1]))
        if dst_parent["type"] != "dir":
            raise Rejected("path component unavailable or not a directory")
        dst_name = dst_parts[-1]
        node = src_parent["children"].get(src_name)
        if node is None:
            raise Rejected("source does not exist")
        if node["type"] not in ("file", "dir"):
            raise Rejected("only regular files and directories can be renamed")
        if dst_name in dst_parent["children"]:
            raise Rejected("destination already exists; rename refuses overwrite")
        dst_parent["children"][dst_name] = src_parent["children"].pop(src_name)
        return {"ok": True}

    def _fx_delete(self, params):
        info, parent, name = self._fx_parent(params["root"], params["path"])
        blocked = self._writable(info, params.get("confirm", False))
        if blocked:
            return blocked
        if params.get("confirm") is not True:
            return readonly("删除需要明确确认")
        node = parent["children"].get(name)
        if node is None:
            raise Rejected("entry does not exist")
        if node["type"] == "dir":
            if node["children"]:
                raise Rejected("directory is not empty; recursive delete is not supported")
        elif node["type"] != "file":
            raise Rejected("only regular files and empty directories can be deleted")
        del parent["children"][name]
        return {"ok": True}


def _fixture_tree():
    counter = [0]

    def node(kind, **extra):
        counter[0] += 1
        base = {"type": kind, "mtime_ns": 1_700_000_000_000_000_000 + counter[0] * 1_000_000,
                "ino": counter[0]}
        base.update(extra)
        return base

    def directory(children):
        return node("dir", children=children, mode=0o755)

    def file(data, mode=0o644):
        return node("file", data=data, mode=mode)

    return {
        "data": directory({
            "haos-manager": directory({}),
            "backups": directory({}),
            "addons": directory({"local": directory({"demo": directory({
                "config.yaml": file(b'name: demo\nversion: "1.0"\n'),
            })})}),
            "notes.txt": file("宿主文件管理演示数据。\n第二行：可以编辑并保存。\n".encode("utf-8")),
            "binary.bin": file(bytes(range(256))),
        }),
        "overlay": directory({
            "etc": directory({
                "default": directory({"dropbear": file(b"DROPBEAR_ARGS=\n")}),
                "hostname": file(b"homeassistant\n"),
            }),
            "root": directory({".ssh": directory({"authorized_keys": file(b"", 0o600)})}),
        }),
        "boot": directory({
            "config.txt": file(b"# Rock 5B boot config (demo)\n"),
            "overlays": directory({}),
        }),
        "etc": directory({
            "hostname": file(b"homeassistant\n"),
            "default": directory({"dropbear": file(b"DROPBEAR_ARGS=\n")}),
            "os-release": file(b'NAME="Home Assistant OS"\nVERSION="18.5"\n'),
        }),
        "root": directory({".ssh": directory({"authorized_keys": file(b"", 0o600)})}),
    }