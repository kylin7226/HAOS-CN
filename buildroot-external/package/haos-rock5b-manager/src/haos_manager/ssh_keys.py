from __future__ import annotations

import base64
import binascii
import hashlib
import math
import re
import subprocess


class PublicKeyError(ValueError):
    """Public key rejection with no submitted values or subprocess diagnostics."""


_MAX_LINE = 4096
_MAX_BLOB = 1100
_LINE = re.compile(
    r"[ \t]*(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256)[ \t]+"
    r"([A-Za-z0-9+/]+={0,2})(?:[ \t]+([A-Za-z0-9_.@-]{1,80}))?[ \t]*"
)
_OPENSSL_COMMAND = ("/usr/bin/openssl", "pkey", "-pubin", "-inform", "DER", "-pubcheck")
_OPENSSL_TIMEOUT = 3
_EC_SPKI_PREFIX = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")


class _Wire:
    def __init__(self, blob: bytes):
        self.blob = blob
        self.offset = 0

    def string(self, maximum: int) -> bytes:
        remaining = len(self.blob) - self.offset
        if remaining < 4:
            raise PublicKeyError("malformed public key")
        length = int.from_bytes(self.blob[self.offset:self.offset + 4], "big")
        if not 0 < length <= maximum or length > remaining - 4:
            raise PublicKeyError("malformed public key")
        start = self.offset + 4
        self.offset = start + length
        return self.blob[start:self.offset]

    def eof(self) -> None:
        if self.offset != len(self.blob):
            raise PublicKeyError("malformed public key")


def _positive_mpint(raw: bytes) -> int:
    if raw[0] & 0x80 or raw == b"\x00":
        raise PublicKeyError("invalid RSA public key")
    if raw[0] == 0 and (len(raw) == 1 or not raw[1] & 0x80):
        raise PublicKeyError("invalid RSA public key")
    return int.from_bytes(raw, "big")


def _check_ec_public_key(point: bytes) -> None:
    der = _EC_SPKI_PREFIX + point
    try:
        result = subprocess.run(
            _OPENSSL_COMMAND, input=der, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=_OPENSSL_TIMEOUT, check=False,
            shell=False, close_fds=True, cwd="/",
            env={"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C",
                 "HOME": "/", "OPENSSL_CONF": "/dev/null"},
        )
    except (OSError, subprocess.SubprocessError):
        raise PublicKeyError("public key validation unavailable") from None
    if result.returncode != 0:
        raise PublicKeyError("invalid ECDSA public key")


def parse_public_key(value: str) -> dict[str, str]:
    if type(value) is not str or not 0 < len(value) <= _MAX_LINE:
        raise PublicKeyError("invalid public key line")
    match = _LINE.fullmatch(value)
    if match is None:
        raise PublicKeyError("invalid public key line")
    algorithm, encoded, comment = match.groups()
    if len(encoded) > 4 * ((_MAX_BLOB + 2) // 3):
        raise PublicKeyError("public key blob too large")
    try:
        blob = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
    except (ValueError, binascii.Error):
        raise PublicKeyError("malformed public key") from None
    if not 0 < len(blob) <= _MAX_BLOB:
        raise PublicKeyError("public key blob too large")
    canonical = base64.b64encode(blob).decode("ascii")
    if encoded != canonical and encoded != canonical.rstrip("="):
        raise PublicKeyError("noncanonical public key encoding")

    wire = _Wire(blob)
    if wire.string(19) != algorithm.encode("ascii"):
        raise PublicKeyError("public key algorithm mismatch")
    point = None
    if algorithm == "ssh-ed25519":
        if len(wire.string(32)) != 32:
            raise PublicKeyError("invalid Ed25519 public key")
    elif algorithm == "ssh-rsa":
        exponent = _positive_mpint(wire.string(5))
        modulus = _positive_mpint(wire.string(1025))
        if (not 3072 <= modulus.bit_length() <= 8192 or not modulus & 1
                or not 65537 <= exponent <= 0xFFFFFFFF or not exponent & 1
                or math.gcd(exponent, modulus) != 1):
            raise PublicKeyError("invalid RSA public key")
    else:
        if wire.string(8) != b"nistp256":
            raise PublicKeyError("invalid ECDSA curve")
        point = wire.string(65)
        if len(point) != 65 or point[0] != 4:
            raise PublicKeyError("invalid ECDSA public key")
    wire.eof()
    if point is not None:
        _check_ec_public_key(point)

    fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
    comment = comment or ""
    line = f"{algorithm} {canonical}" + (f" {comment}" if comment else "")
    return {"algorithm": algorithm, "fingerprint": fingerprint, "comment": comment, "line": line}
