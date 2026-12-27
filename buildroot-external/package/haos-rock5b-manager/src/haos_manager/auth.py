import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import stat
import time


def atomic_json(path, value, mode=0o600):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("拒绝符号链接配置")
    name = path.parent / ("." + path.name + "." + secrets.token_hex(8))
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    os.fchmod(fd, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        name.unlink(missing_ok=True)


def password_record(username, password):
    if not isinstance(username, str) or not username.isascii() or not username.isalnum() or not 1 <= len(username) <= 32:
        raise ValueError("用户名必须为 1–32 个英文字母或数字")
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("密码长度必须为 12–256 个字符")
    salt = secrets.token_bytes(32)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)
    return {"version": 1, "username": username, "salt": salt.hex(), "digest": digest.hex()}


def verify_password(record, username, password):
    if not isinstance(username, str) or not isinstance(password, str) or len(password) > 256:
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(record["salt"]), n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)
    return hmac.compare_digest(digest.hex(), record["digest"]) and hmac.compare_digest(username, record["username"])


def private_json(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_size > 65536:
            raise ValueError("凭据文件权限或长度无效")
        return json.load(stream)


class Sessions:
    def __init__(self, clock=time.monotonic, idle=900, absolute=28800, maximum=32):
        self.clock = clock
        self.idle = idle
        self.absolute = absolute
        self.maximum = maximum
        self.entries = {}
        self.tickets = {}

    def create(self, old=None):
        self.revoke(old)
        self.expire()
        if len(self.entries) >= self.maximum:
            raise ValueError("会话数量已达上限")
        token = secrets.token_urlsafe(32)
        now = self.clock()
        self.entries[token] = {"created": now, "seen": now, "csrf": secrets.token_urlsafe(32)}
        return token, self.entries[token]

    def get(self, token, touch=True):
        entry = self.entries.get(token)
        now = self.clock()
        if entry and (now - entry["seen"] >= self.idle or now - entry["created"] >= self.absolute):
            self.revoke(token)
            return None
        if entry and touch:
            entry["seen"] = now
        return entry

    def revoke(self, token):
        self.entries.pop(token, None)
        for key, value in list(self.tickets.items()):
            if value["session"] == token:
                del self.tickets[key]

    def expire(self):
        for token in list(self.entries):
            self.get(token, touch=False)
        for key, value in list(self.tickets.items()):
            if value["expires"] <= self.clock():
                del self.tickets[key]

    def grant(self, session, target):
        self.expire()
        if not self.get(session) or len(self.tickets) >= self.maximum:
            raise ValueError("授权会话无效或数量超限")
        ticket = secrets.token_urlsafe(32)
        self.tickets[ticket] = {"session": session, "target": target, "expires": self.clock() + 30}
        return ticket

    def consume(self, ticket, session):
        value = self.tickets.pop(ticket, None)
        if not value or value["session"] != session or value["expires"] <= self.clock() or not self.get(session):
            raise ValueError("终端授权已过期或已使用")
        return value["target"]


class Throttle:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.failures = []

    def check(self):
        now = self.clock()
        self.failures = [item for item in self.failures if now - item < 60]
        if len(self.failures) >= 5:
            raise ValueError("登录尝试过多，请稍后重试")

    def failed(self):
        self.failures.append(self.clock())
