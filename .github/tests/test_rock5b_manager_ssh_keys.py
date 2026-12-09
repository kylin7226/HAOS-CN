import base64
import hashlib
import math
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "buildroot-external/package/haos-rock5b-manager/src"
sys.path.insert(0, str(SOURCE))
from haos_manager import ssh_keys
from haos_manager.ssh_keys import PublicKeyError, parse_public_key


ED25519_PUBLIC = bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
)
P256_GENERATOR = bytes.fromhex(
    "04"
    "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
    "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5"
)


def wire_string(value):
    return len(value).to_bytes(4, "big") + value


def mpint(value):
    raw = value.to_bytes((value.bit_length() + 7) // 8 or 1, "big")
    return (b"\x00" + raw) if raw[0] & 0x80 else raw


def public_modulus(bits, exponent=65537):
    value = (1 << (bits - 1)) | 1
    while math.gcd(value, exponent) != 1:
        value += 2
    return value


def rsa_blob(bits=3072, exponent=65537, modulus=None):
    if modulus is None:
        modulus = public_modulus(bits, exponent)
    return (wire_string(b"ssh-rsa") + wire_string(mpint(exponent))
            + wire_string(mpint(modulus)))


def ed_blob(key=ED25519_PUBLIC):
    return wire_string(b"ssh-ed25519") + wire_string(key)


def ec_blob(point=P256_GENERATOR, curve=b"nistp256"):
    return (wire_string(b"ecdsa-sha2-nistp256") + wire_string(curve)
            + wire_string(point))


def key_line(algorithm, blob, comment=""):
    line = algorithm + " " + base64.b64encode(blob).decode("ascii")
    return line + (" " + comment if comment else "")


class PublicKeyTests(unittest.TestCase):
    def assert_rejected(self, value):
        with self.assertRaises(PublicKeyError) as caught:
            parse_public_key(value)
        self.assertIsInstance(caught.exception, ValueError)
        return caught.exception

    def test_ed25519_interface_and_full_blob_fingerprint(self):
        blob = ed_blob()
        line = key_line("ssh-ed25519", blob, "fixture.user@host-1")
        with patch.object(ssh_keys.subprocess, "run", side_effect=AssertionError("spawn")):
            result = parse_public_key(line)
        expected = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
        self.assertEqual(result, {"algorithm": "ssh-ed25519", "fingerprint": expected,
                                  "comment": "fixture.user@host-1", "line": line})
        self.assertEqual(len(result["fingerprint"]), 50)
        self.assertNotIn("=", result["fingerprint"])
        self.assertNotIn("\n", result["line"])
        raw_fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(ED25519_PUBLIC).digest()).decode().rstrip("=")
        self.assertNotEqual(result["fingerprint"], raw_fingerprint)

    def test_line_normalization_and_comment_independence(self):
        for algorithm, blob in (("ssh-ed25519", ed_blob()), ("ssh-rsa", rsa_blob())):
            original = parse_public_key(key_line(algorithm, blob))
            self.assertEqual(original["comment"], "")
            encoded = base64.b64encode(blob).decode()
            for value in (f"  {algorithm}\t {encoded}\tfixture_1  ",
                          f"{algorithm} {encoded.rstrip('=')} fixture_1"):
                with self.subTest(value=value):
                    result = parse_public_key(value)
                    self.assertEqual(result["line"], f"{algorithm} {encoded} fixture_1")
                    self.assertEqual(result["fingerprint"], original["fingerprint"])
                    self.assertEqual(parse_public_key(result["line"]), result)

    def test_exact_4096_character_input_limit(self):
        line = key_line("ssh-ed25519", ed_blob())
        boundary = line + " " * (4096 - len(line))
        self.assertEqual(parse_public_key(boundary)["line"], line)
        with patch.object(ssh_keys.base64, "b64decode", side_effect=AssertionError("decode")):
            self.assert_rejected(boundary + " ")
            self.assert_rejected("x" * 100000)

    def test_restricted_comment_limit(self):
        self.assertEqual(parse_public_key(key_line("ssh-ed25519", ed_blob(), "a" * 80))["comment"], "a" * 80)
        for comment in ("a" * 81, "two words", "$(id)", "a;id", "a,b", '"a"',
                        "a/b", "a\\b", "a=b", "中文", "a\x7fb", "a\x00b"):
            with self.subTest(comment=comment):
                self.assert_rejected(key_line("ssh-ed25519", ed_blob(), comment))

    def test_single_line_and_control_characters(self):
        line = key_line("ssh-ed25519", ed_blob())
        for separator in ("\n", "\r", "\r\n", "\v", "\f", "\x00", "\x85", "\u2028", "\u2029"):
            with self.subTest(separator=separator):
                for value in (separator + line, line + separator, line + separator + line):
                    self.assert_rejected(value)

    def test_non_string_empty_and_authorized_keys_options(self):
        line = key_line("ssh-ed25519", ed_blob())
        for value in (None, True, 7, b"ssh-ed25519 AAAA", [], {}, "", " \t ",
                      'command="id" ' + line, "restrict " + line,
                      'from="127.0.0.1",no-pty ' + line, "no-port-forwarding " + line):
            with self.subTest(value=value):
                self.assert_rejected(value)

    def test_private_key_formats_rejected_without_execution(self):
        values = ("-----BEGIN OPENSSH PRIVATE KEY----- synthetic -----END OPENSSH PRIVATE KEY-----",
                  "-----BEGIN RSA PRIVATE KEY-----", "-----BEGIN EC PRIVATE KEY-----",
                  "-----BEGIN PRIVATE KEY-----", "-----BEGIN ENCRYPTED PRIVATE KEY-----",
                  "PuTTY-User-Key-File-3: ssh-ed25519",
                  key_line("ssh-ed25519", b"openssh-key-v1\x00" + b"public-fixture" * 4))
        with patch.object(ssh_keys.subprocess, "run", side_effect=AssertionError("spawn")):
            for value in values:
                self.assert_rejected(value)

    def test_ed25519_exact_32_bytes_including_old_31_byte_bypass(self):
        for size in (0, 1, 30, 31, 33, 64):
            with self.subTest(size=size):
                self.assert_rejected(key_line("ssh-ed25519", ed_blob(b"\x01" * size)))
        old_bypass = ed_blob(b"\x01" * 31)
        algorithm_length = int.from_bytes(old_bypass[:4], "big")
        self.assertGreaterEqual(len(old_bypass), algorithm_length + 20)
        self.assert_rejected(key_line("ssh-ed25519", old_bypass))

    def test_every_ed25519_truncation(self):
        blob = ed_blob()
        for size in range(len(blob)):
            with self.subTest(size=size):
                self.assert_rejected(key_line("ssh-ed25519", blob[:size]))

    def test_uint32_wire_length_overflows(self):
        for blob in (b"\xff\xff\xff\xff" + b"ssh-ed25519",
                     wire_string(b"ssh-ed25519") + b"\xff\xff\xff\xff" + ED25519_PUBLIC,
                     wire_string(b"ssh-ed25519") + b"\x00\x00\x00\x20" + ED25519_PUBLIC[:31],
                     wire_string(b"ssh-rsa") + b"\xff\xff\xff\xff" + b"\x01"):
            algorithm = "ssh-rsa" if b"ssh-rsa" in blob else "ssh-ed25519"
            self.assert_rejected(key_line(algorithm, blob))

    def test_eof_required_for_all_algorithms_before_openssl(self):
        with patch.object(ssh_keys.subprocess, "run", side_effect=AssertionError("spawn")):
            for algorithm, blob in (("ssh-ed25519", ed_blob()), ("ssh-rsa", rsa_blob()),
                                    ("ecdsa-sha2-nistp256", ec_blob())):
                for trailing in (b"\x00", b"suffix", wire_string(b"extra"), b"\x00" * 4):
                    with self.subTest(algorithm=algorithm, trailing=trailing):
                        self.assert_rejected(key_line(algorithm, blob + trailing))

    def test_algorithm_mismatch_and_unsupported_algorithms(self):
        for value in (key_line("ssh-ed25519", rsa_blob()), key_line("ssh-rsa", ed_blob()),
                      key_line("ecdsa-sha2-nistp256", ed_blob()),
                      key_line("ssh-dss", ed_blob()), key_line("rsa-sha2-256", rsa_blob()),
                      key_line("ecdsa-sha2-nistp384", ec_blob()),
                      key_line("sk-ssh-ed25519@openssh.com", ed_blob()),
                      key_line("ssh-ed25519-cert-v01@openssh.com", ed_blob()),
                      key_line("ssh-ed25519", wire_string(b"ssh-ed25519\x00") + wire_string(ED25519_PUBLIC))):
            self.assert_rejected(value)

    def test_base64_alphabet_padding_and_pad_bits(self):
        blob = rsa_blob()
        canonical = base64.b64encode(blob).decode()
        self.assertTrue(canonical.endswith("="))
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        alias = alphabet[alphabet.index(canonical[-2]) + 1]
        bad_pad_bits = canonical[:-2] + alias + "="
        self.assertEqual(base64.b64decode(bad_pad_bits), blob)
        self.assertEqual(str(self.assert_rejected("ssh-rsa " + bad_pad_bits)),
                         "noncanonical public key encoding")
        for encoded in ("A", "AAAA!", "AA_A", "AA-A", "AA=A", "AAAA====",
                        canonical + "=", bad_pad_bits, canonical[:-1] + "A=", "="):
            with self.subTest(encoded=encoded):
                self.assert_rejected("ssh-rsa " + encoded)
        ed_encoded = base64.b64encode(ed_blob()).decode()
        for encoded in (ed_encoded + "=", ed_encoded + "=="):
            self.assert_rejected("ssh-ed25519 " + encoded)

    def test_blob_allocation_limit_before_decoding(self):
        with patch.object(ssh_keys.base64, "b64decode", side_effect=AssertionError("decode")):
            self.assert_rejected("ssh-ed25519 " + "A" * 1469)
        self.assert_rejected(key_line("ssh-ed25519", b"\x01" * 1101))
        self.assert_rejected(key_line("ssh-ed25519", b"\x01" * 1100))

    def test_rsa_bit_length_boundaries_without_external_process(self):
        with patch.object(ssh_keys.subprocess, "run", side_effect=AssertionError("spawn")):
            for bits in (3072, 4096, 8192):
                with self.subTest(bits=bits):
                    line = key_line("ssh-rsa", rsa_blob(bits))
                    self.assertEqual(parse_public_key(line)["line"], line)
            for bits in (1024, 2048, 3071, 8193):
                with self.subTest(bits=bits):
                    self.assert_rejected(key_line("ssh-rsa", rsa_blob(bits)))

    def test_rsa_canonical_positive_mpint_exponents(self):
        n = wire_string(mpint(public_modulus(3072)))
        for exponent in (b"", b"\x00", b"\x80", b"\xff", b"\x00\x01\x00\x01",
                         b"\x00\x00\x01\x00\x01", b"\x00\x00\x00\x00\x00\x01"):
            with self.subTest(exponent=exponent):
                blob = wire_string(b"ssh-rsa") + wire_string(exponent) + n
                self.assert_rejected(key_line("ssh-rsa", blob))

    def test_rsa_canonical_positive_mpint_moduli(self):
        canonical = mpint(public_modulus(3072))
        self.assertEqual(canonical[0], 0)
        for modulus in (b"", b"\x00", b"\x01", canonical[1:], b"\x00" + canonical,
                        b"\x00\x7f" + b"\x01" * 383, b"\xff" * 384):
            with self.subTest(modulus=modulus):
                blob = wire_string(b"ssh-rsa") + wire_string(mpint(65537)) + wire_string(modulus)
                self.assert_rejected(key_line("ssh-rsa", blob))

    def test_rsa_safe_exponent_range_and_parity(self):
        for exponent in (1, 3, 17, 65535, 65536, 65538, 0xFFFFFFFE, 0x100000001):
            with self.subTest(exponent=exponent):
                self.assert_rejected(key_line("ssh-rsa", rsa_blob(exponent=exponent)))
        for exponent in (65537, 65539, 0xFFFFFFFF):
            self.assertEqual(parse_public_key(key_line("ssh-rsa", rsa_blob(exponent=exponent)))["algorithm"], "ssh-rsa")

    def test_rsa_even_modulus_and_non_coprime_exponent(self):
        self.assert_rejected(key_line("ssh-rsa", rsa_blob(modulus=1 << 3071)))
        modulus = ((1 << 3071) // 65537 + 1) * 65537
        if not modulus & 1:
            modulus += 65537
        self.assertEqual(modulus.bit_length(), 3072)
        self.assertEqual(modulus % 65537, 0)
        self.assert_rejected(key_line("ssh-rsa", rsa_blob(modulus=modulus)))

    def test_rsa_truncated_fields_and_excessive_lengths(self):
        blob = rsa_blob()
        for truncated in (blob[:11], blob[:14], blob[:18], blob[:-1]):
            self.assert_rejected(key_line("ssh-rsa", truncated))
        oversized = wire_string(b"ssh-rsa") + wire_string(mpint(65537)) + b"\xff\xff\xff\xff"
        self.assert_rejected(key_line("ssh-rsa", oversized))

    def test_ecdsa_curve_and_point_shape_before_openssl(self):
        with patch.object(ssh_keys.subprocess, "run", side_effect=AssertionError("spawn")):
            for curve in (b"", b"nistp384", b"prime256v1", b"nistp256\x00", b"NISTP256"):
                self.assert_rejected(key_line("ecdsa-sha2-nistp256", ec_blob(curve=curve)))
            for point in (b"", b"\x00", b"\x02" + P256_GENERATOR[1:33],
                          b"\x03" + P256_GENERATOR[1:33], b"\x06" + P256_GENERATOR[1:],
                          b"\x07" + P256_GENERATOR[1:], P256_GENERATOR[:-1], P256_GENERATOR + b"\x00"):
                self.assert_rejected(key_line("ecdsa-sha2-nistp256", ec_blob(point)))

    def test_ecdsa_fixed_command_public_der_safe_environment_and_output(self):
        with patch.dict(os.environ, {"LD_PRELOAD": "do-not-inherit", "OPENSSL_CONF": "/private",
                                     "OPENSSL_MODULES": "/private", "HTTPS_PROXY": "http://private"}), \
                patch.object(ssh_keys.subprocess, "run", return_value=Mock(returncode=0)) as run:
            line = key_line("ecdsa-sha2-nistp256", ec_blob(), "public-generator")
            self.assertEqual(parse_public_key(line)["line"], line)
        run.assert_called_once()
        self.assertEqual(run.call_args.args, (("/usr/bin/openssl", "pkey", "-pubin", "-inform", "DER", "-pubcheck"),))
        options = run.call_args.kwargs
        expected_der = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200") + P256_GENERATOR
        self.assertEqual(options["input"], expected_der)
        self.assertEqual(len(options["input"]), 91)
        self.assertEqual(options["stdout"], subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertEqual(options["timeout"], 3)
        self.assertFalse(options["shell"])
        self.assertTrue(options["close_fds"])
        self.assertEqual(options["cwd"], "/")
        self.assertEqual(options["env"], {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C",
                                           "HOME": "/", "OPENSSL_CONF": "/dev/null"})

    def test_ecdsa_missing_failed_or_timed_out_validator_fails_closed(self):
        line = key_line("ecdsa-sha2-nistp256", ec_blob())
        for failure in (FileNotFoundError("sensitive-fixture"), PermissionError("sensitive-fixture"),
                        OSError("sensitive-fixture"),
                        subprocess.TimeoutExpired("sensitive-fixture", 3, output=b"sensitive-fixture")):
            with self.subTest(failure=type(failure).__name__), \
                    patch.object(ssh_keys.subprocess, "run", side_effect=failure) as run:
                error = self.assert_rejected(line)
                self.assertNotIn("sensitive-fixture", str(error))
                self.assertIsNone(error.__cause__)
                self.assertTrue(error.__suppress_context__)
                run.assert_called_once()
        for returncode in (1, -9):
            with patch.object(ssh_keys.subprocess, "run", return_value=Mock(returncode=returncode,
                                                                          stdout=b"sensitive-fixture",
                                                                          stderr=b"sensitive-fixture")):
                self.assertNotIn("sensitive-fixture", str(self.assert_rejected(line)))

    def test_missing_openssl_does_not_disable_ed25519_or_rsa(self):
        with patch.object(ssh_keys.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(parse_public_key(key_line("ssh-ed25519", ed_blob()))["algorithm"], "ssh-ed25519")
            self.assertEqual(parse_public_key(key_line("ssh-rsa", rsa_blob()))["algorithm"], "ssh-rsa")
            self.assert_rejected(key_line("ecdsa-sha2-nistp256", ec_blob()))

    def test_errors_do_not_echo_input(self):
        secret = "never-display-sensitive-fixture"
        for value in (secret, key_line("ssh-ed25519", ed_blob(b"x" * 31), secret),
                      "ssh-rsa !!!! " + secret, key_line("ssh-rsa", rsa_blob(2048), secret)):
            self.assertNotIn(secret, str(self.assert_rejected(value)))


@unittest.skipUnless(os.access("/usr/bin/openssl", os.X_OK), "fixed OpenSSL validator unavailable")
class OpenSSLPublicFixtureTests(unittest.TestCase):
    def test_standard_p256_generator_is_accepted_by_real_openssl(self):
        line = key_line("ecdsa-sha2-nistp256", ec_blob(), "public-generator")
        result = parse_public_key(line)
        self.assertEqual(result["line"], line)
        self.assertEqual(result["algorithm"], "ecdsa-sha2-nistp256")

    def test_off_curve_and_out_of_field_points_rejected_by_real_openssl(self):
        for point in (b"\x04" + b"\x00" * 64, P256_GENERATOR[:-1] + b"\xf4",
                      b"\x04" + b"\xff" * 32 + P256_GENERATOR[33:],
                      b"\x04" + P256_GENERATOR[1:33] + b"\xff" * 32):
            with self.subTest(point=point.hex()):
                with self.assertRaises(PublicKeyError):
                    parse_public_key(key_line("ecdsa-sha2-nistp256", ec_blob(point)))


if __name__ == "__main__":
    unittest.main()
