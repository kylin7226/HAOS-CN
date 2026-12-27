import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
import unittest

from test_rock5b import ROOT, run
from test_rock5b_releases import load_script


SCRIPTS = ROOT / ".github/scripts"
BOARD_HOOK = ROOT / "buildroot-external/board/radxa/rock5b/haos-hook.sh"
BASENAME = "haos_rock5b-18.5"
unsigned = load_script("prepare-rock5b-unsigned-build")
release = load_script("prepare-rock5b-release")
UPSTREAM_SIGNING = '''function prepare_rauc_signing() {
    local key="/build/key.pem"
    local cert="/build/cert.pem"

    if [ ! -f "${key}" ]; then
        echo "Generating a self-signed certificate for development"
        "${BR2_EXTERNAL_HAOS_PATH}"/scripts/generate-signing-key.sh "${cert}" "${key}"
    fi
}'''
UPSTREAM_SIGNING_DEV = r"""function prepare_rauc_signing() {
    if [ -f "${RAUC_KEY}" ] && [ -f "${RAUC_CERT}" ]; then
        return
    fi

    # Generate a key pair only when both default files are missing, so an existing key or certificate is never overwritten
    if [ "${RAUC_KEY}" != "${RAUC_KEY_DEFAULT}" ] || [ "${RAUC_CERT}" != "${RAUC_CERT_DEFAULT}" ] \
        || [ -e "${RAUC_KEY}" ] || [ -e "${RAUC_CERT}" ]; then
        echo "ERROR: RAUC signing key '${RAUC_KEY}' or certificate '${RAUC_CERT}' not found." >&2
        exit 1
    fi
    echo "Generating a self-signed certificate for development"
    "${BR2_EXTERNAL_HAOS_PATH}"/scripts/generate-signing-key.sh "${RAUC_CERT}" "${RAUC_KEY}"
}"""
UPSTREAM_RAUC_IMAGE = '''image "${IMAGE_NAME}.raucb" {
\tinclude("image-raucb-${BOOT_SPL_TYPE}.cfg")
}'''
MANIFEST = '''[update]
compatible=haos-rock5b
version=18.5
[bundle]
format=verity
[hooks]
filename=hook
hooks=install-check;
[image.boot]
filename=boot.vfat
hooks=install;
[image.kernel]
filename=kernel.img
[image.rootfs]
filename=rootfs.img
[image.spl]
filename=spl.img
hooks=install;
'''
PAYLOAD_NAMES = {"manifest.raucm", "hook", "spl.img", "boot.vfat", "kernel.img", "rootfs.img"}


def environment(**values):
    # Ambient credentials and executables must never enter the test signer.
    return dict(PATH="/usr/bin:/bin", LC_ALL="C", **values)


def snapshot(tree):
    result = {}
    for path in tree.rglob("*"):
        relative = str(path.relative_to(tree))
        if path.is_symlink():
            result[relative] = ("link", os.readlink(path))
        elif path.is_file():
            result[relative] = ("file", path.read_bytes(), path.stat().st_mode & 0o777)
        else:
            result[relative] = ("directory",)
    return result


class TemporaryTree(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rock5b-signing-test-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)


class TestCertificates:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        temp = tempfile.TemporaryDirectory(prefix="rock5b-TEST-certificates-")
        cls.addClassCleanup(temp.cleanup)
        cls.certificates = Path(temp.name)
        for name, days in (("trusted", "1000"), ("untrusted", "1000"), ("short", "1")):
            result = run("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                         "ec_paramgen_curve:prime256v1", "-nodes", "-days", days,
                         "-subj", f"/CN=TEMPORARY TEST ONLY Rock5B {name}/",
                         "-keyout", str(cls.certificates / f"{name}.key"),
                         "-out", str(cls.certificates / f"{name}.crt"),
                         env=environment())
            if result.returncode:
                raise RuntimeError("Unable to generate temporary TEST certificates")
        cls.public_certificate = (cls.certificates / "trusted.crt").read_text()
        cls.test_private_key = (cls.certificates / "trusted.key").read_text()


class UnsignedBuildTests(TemporaryTree):
    def make_tree(self):
        tree = self.base / "build"
        external = tree / "buildroot-external"
        (external / "scripts").mkdir(parents=True)
        (external / "genimage").mkdir()
        (tree / "cert.pem").write_text("public certificate fixture\n")
        signing = external / "scripts/rauc.sh"
        genimage = external / "genimage/genimage.cfg"
        signing.write_text("#!/bin/bash\n" + UPSTREAM_SIGNING + "\nuntouched_signing_tail\n")
        genimage.write_text('image "disk.img" {}\n' + UPSTREAM_RAUC_IMAGE + '\nimage "other.img" {}\n')
        return tree, signing, genimage

    def test_actual_helper_removes_only_signing_and_bundle_generation(self):
        tree, signing, genimage = self.make_tree()
        old_signing, old_genimage = signing.read_text(), genimage.read_text()
        unsigned.prepare(tree)
        self.assertEqual(signing.read_text(), old_signing.replace(UPSTREAM_SIGNING, unsigned.CERTIFICATE_ONLY))
        self.assertEqual(genimage.read_text(), old_genimage.replace(UPSTREAM_RAUC_IMAGE, ""))
        self.assertNotIn("generate-signing-key.sh", signing.read_text())
        self.assertFalse((tree / "key.pem").exists())
        before = snapshot(tree)
        with self.assertRaisesRegex(ValueError, "Upstream signing interface changed"):
            unsigned.prepare(tree)
        self.assertEqual(snapshot(tree), before)

    def test_dev_19_signing_interface_is_supported(self):
        tree, signing, genimage = self.make_tree()
        old = signing.read_text()
        signing.write_text(old.replace(UPSTREAM_SIGNING, UPSTREAM_SIGNING_DEV))
        before_signing, before_genimage = signing.read_text(), genimage.read_text()
        unsigned.prepare(tree)
        self.assertEqual(signing.read_text(),
                         before_signing.replace(UPSTREAM_SIGNING_DEV, unsigned.CERTIFICATE_ONLY))
        self.assertEqual(genimage.read_text(), before_genimage.replace(UPSTREAM_RAUC_IMAGE, ""))
        self.assertNotIn("generate-signing-key.sh", signing.read_text())

    def test_changed_or_duplicate_upstream_interfaces_fail_without_partial_writes(self):
        for interface in ("signing", "genimage"):
            for mutation in ("missing", "changed", "duplicate"):
                with self.subTest(interface=interface, mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                    self.base = Path(tmp)
                    tree, signing, genimage = self.make_tree()
                    path, original = ((signing, UPSTREAM_SIGNING) if interface == "signing"
                                      else (genimage, UPSTREAM_RAUC_IMAGE))
                    changed = {"missing": "", "changed": original.replace("{", "{ ", 1),
                               "duplicate": original + "\n" + original}[mutation]
                    path.write_text(path.read_text().replace(original, changed))
                    before = snapshot(tree)
                    with self.assertRaisesRegex(ValueError, "Upstream signing interface changed"):
                        unsigned.prepare(tree)
                    self.assertEqual(snapshot(tree), before)

    def test_existing_keys_including_dangling_links_are_rejected_without_writes(self):
        for kind in ("file", "empty", "directory", "symlink", "dangling"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                self.base = Path(tmp)
                tree, _, _ = self.make_tree()
                key = tree / "key.pem"
                if kind == "directory":
                    key.mkdir()
                elif kind in ("symlink", "dangling"):
                    key.symlink_to("cert.pem" if kind == "symlink" else "missing")
                else:
                    key.write_text("not a real private key" if kind == "file" else "")
                before = snapshot(tree)
                with self.assertRaisesRegex(ValueError, "private key"):
                    unsigned.prepare(tree)
                self.assertEqual(snapshot(tree), before)

    def test_missing_certificate_and_board_specific_config_fail_without_writes(self):
        for kind in ("missing", "empty", "directory", "board-config"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                self.base = Path(tmp)
                tree, _, _ = self.make_tree()
                cert = tree / "cert.pem"
                if kind == "board-config":
                    config = tree / "buildroot-external/board/radxa/rock5b/genimage.cfg"
                    config.parent.mkdir(parents=True)
                    config.write_text("unreviewed config")
                else:
                    cert.unlink()
                    if kind == "empty":
                        cert.touch()
                    elif kind == "directory":
                        cert.mkdir()
                before = snapshot(tree)
                with self.assertRaises(ValueError):
                    unsigned.prepare(tree)
                self.assertEqual(snapshot(tree), before)


class CertificateOnlyTests(TestCertificates, TemporaryTree):
    def prepare_certificate(self, certificate, **values):
        env = environment(RAUC_CERTIFICATE=certificate, TMPDIR=str(self.base), **values)
        return run("bash", str(SCRIPTS / "prepare-rauc-signing.sh"), "--certificate-only",
                   str(self.output), env=env)

    def setUp(self):
        super().setUp()
        self.output = self.base / "output"
        self.output.mkdir()

    def test_public_only_mode_needs_no_key_and_ignores_key_environment(self):
        for values in ({}, {"RAUC_PRIVATE_KEY": "invalid TEST value, deliberately unused"}):
            with self.subTest(private_environment=bool(values)):
                result = self.prepare_certificate(self.public_certificate, **values)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual({p.name for p in self.output.iterdir()}, {"cert.pem"})
                self.assertEqual((self.output / "cert.pem").read_text().rstrip(), self.public_certificate.rstrip())
                self.assertEqual((self.output / "cert.pem").stat().st_mode & 0o777, 0o644)
                self.assertEqual({p.name for p in self.base.iterdir()}, {"output"})

    def test_public_only_mode_refuses_existing_key_without_replacing_certificate(self):
        for kind in ("file", "directory", "dangling-link"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                self.base = Path(tmp)
                self.output = self.base / "output"
                self.output.mkdir()
                (self.output / "cert.pem").write_text("must remain untouched")
                key = self.output / "key.pem"
                if kind == "file":
                    key.write_text("non-secret TEST sentinel")
                elif kind == "directory":
                    key.mkdir()
                else:
                    key.symlink_to("missing")
                before = snapshot(self.output)
                result = self.prepare_certificate(self.public_certificate)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("must not contain a private key", result.stderr)
                self.assertEqual(snapshot(self.output), before)

    def test_bad_public_certificate_leaves_no_partial_output_or_temporary_files(self):
        for certificate in ("", "invalid TEST certificate", (self.certificates / "short.crt").read_text()):
            with self.subTest(short_or_invalid=certificate != self.public_certificate):
                result = self.prepare_certificate(certificate)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(snapshot(self.output), {})
                self.assertEqual({p.name for p in self.base.iterdir()}, {"output"})


class BoardDeferredPayloadTests(TestCertificates, TemporaryTree):
    def setUp(self):
        super().setUp()
        self.images = self.base / "images"
        self.images.mkdir()
        self.external = self.base / "external"
        (self.external / "ota").mkdir(parents=True)
        self.target = self.base / "target"
        (self.target / "etc/rauc").mkdir(parents=True)
        self.hook_marker = self.base / "hook-executed"
        self.conversion = self.base / "conversion"
        hook = 'printf "hook must not execute" > "$HOOK_EXECUTED"\n'
        (self.external / "ota/rauc-hook").write_text("#!/bin/bash\n" + hook)
        for name in ("spl.img", "boot.vfat", "kernel.img"):
            (self.images / name).write_bytes((name + " mock image").encode())
        self.rootfs = self.base / "system.erofs"
        self.rootfs.write_bytes(b"mock rootfs image")
        (self.target / "etc/rauc/keyring.pem").write_text(self.public_certificate)
        (self.external / "ota/rel-ca-xsign-oldroot.cert.pem").write_text(self.public_certificate)

    def post_image(self, defer=None, spl="true"):
        env = environment(BINARIES_DIR=str(self.images), BR2_EXTERNAL_HAOS_PATH=str(self.external),
                          TARGET_DIR=str(self.target), SYSTEM_IMAGE=str(self.rootfs),
                          BOOT_SPL=spl, RAUC_MANIFEST=MANIFEST,
                          HOOK_EXECUTED=str(self.hook_marker), CONVERSION=str(self.conversion))
        if defer is not None:
            env["HAOS_DEFER_RAUC_SIGNING"] = defer
        script = ('set -euo pipefail\n'
                  'convert_disk_image_xz() { printf "converted\\n" >> "$CONVERSION"; }\n'
                  f'source {shlex.quote(str(BOARD_HOOK))}\nhaos_post_image\n')
        return run("bash", "-c", script, env=env)

    def test_deferred_payload_contains_exact_images_manifest_and_public_certificates(self):
        result = self.post_image("1")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.images / "rauc-payload"
        self.assertEqual({p.name for p in payload.iterdir()}, PAYLOAD_NAMES)
        self.assertEqual((payload / "manifest.raucm").read_text(), MANIFEST + "\n")
        for name in ("spl.img", "boot.vfat", "kernel.img"):
            self.assertEqual((payload / name).read_bytes(), (self.images / name).read_bytes())
        self.assertEqual((payload / "rootfs.img").read_bytes(), self.rootfs.read_bytes())
        self.assertEqual((payload / "hook").read_bytes(), (self.external / "ota/rauc-hook").read_bytes())
        self.assertEqual((payload / "hook").stat().st_mode & 0o777, 0o755)
        for name in ("rauc-keyring.pem", "rauc-intermediate.pem"):
            self.assertEqual((self.images / name).read_text(), self.public_certificate)
        self.assertEqual({p.name for p in self.images.iterdir()},
                         {"spl.img", "boot.vfat", "kernel.img", "rauc-payload",
                          "rauc-keyring.pem", "rauc-intermediate.pem"})
        self.assertFalse(self.hook_marker.exists())
        self.assertEqual(self.conversion.read_text(), "converted\n")

    def test_no_defer_preserves_previous_behavior_and_existing_payload(self):
        payload = self.images / "rauc-payload"
        payload.mkdir()
        (payload / "sentinel").write_text("do not change existing images")
        before = snapshot(self.images)
        for defer in (None, "0"):
            with self.subTest(defer=defer):
                result = self.post_image(defer, spl="false")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(snapshot(self.images), before)
                self.assertFalse(self.hook_marker.exists())
        self.assertEqual(self.conversion.read_text(), "converted\nconverted\n")

    def test_defer_refuses_non_spl_build_before_copying_or_conversion(self):
        before = snapshot(self.images)
        result = self.post_image("1", spl="false")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(snapshot(self.images), before)
        self.assertFalse(self.conversion.exists())


class ReleaseAssetTests(TemporaryTree):
    def make_images(self, directory="images", basename=BASENAME):
        images = self.base / directory
        images.mkdir()
        for name in (f"{basename}.img.xz", f"{basename}.raucb", "build-info.txt"):
            (images / name).write_bytes((name + " TEST artifact\n").encode())
        return images

    def verify_manifest(self, directory, manifest, names):
        expected = "".join(f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}\n"
                           for name in names)
        self.assertEqual((directory / manifest).read_text(), expected)
        self.assertEqual(len((directory / manifest).read_text().splitlines()), len(names))
        result = run("sha256sum", "-c", manifest, cwd=directory, env=environment())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(set(result.stdout.splitlines()), {f"{name}: OK" for name in names})

    def test_rolling_names_are_unique_per_run_and_attempt_and_checksums_match_exact_assets(self):
        seen = set()
        for run_id, attempt in (("42", "1"), ("42", "2"), ("43", "1")):
            with self.subTest(run_id=run_id, attempt=attempt):
                images = self.make_images(f"images-{run_id}-{attempt}")
                outputs = release.prepare(images, BASENAME, run_id, attempt)
                suffix = f"{run_id}.{attempt}"
                self.assertEqual(outputs, {"channel_image": f"{BASENAME}-{suffix}.img.xz",
                                           "channel_bundle": f"{BASENAME}-{suffix}.raucb",
                                           "channel_info": f"build-info.{suffix}.txt",
                                           "channel_sums": f"SHA256SUMS.rock5b.{suffix}"})
                self.assertTrue(seen.isdisjoint(outputs.values()))
                seen.update(outputs.values())
                originals = [f"{BASENAME}.img.xz", f"{BASENAME}.raucb", "build-info.txt"]
                rolling = [outputs[key] for key in ("channel_image", "channel_bundle", "channel_info")]
                channel = images / "channel"
                self.assertEqual({p.name for p in channel.iterdir()}, set(outputs.values()))
                for source, target in zip(originals, rolling):
                    self.assertEqual((images / source).read_bytes(), (channel / target).read_bytes())
                    self.assertEqual((channel / target).stat().st_mode & 0o777, 0o644)
                self.verify_manifest(images, "SHA256SUMS.rock5b", originals)
                self.verify_manifest(channel, outputs["channel_sums"], rolling)

    def test_stable_index_matches_fixed_signed_bundle_and_is_in_stable_checksums_only(self):
        for upstream, revision, version in (("18.5", 1, "18.5.0.1"), ("18.5", 2, "18.5.0.2"),
                                            ("18.5.1", 1, "18.5.1.1"), ("19.0", 1, "19.0.0.1")):
            with self.subTest(upstream=upstream, revision=revision):
                basename = f"haos_rock5b-{version}"
                images = self.make_images(f"stable-{version}", basename)
                bundle = images / f"{basename}.raucb"
                # Signing may replace the bundle; the index must describe the final bytes.
                bundle.write_bytes(b"final SIGNED TEST bundle fixture")
                outputs = release.prepare(images, basename, "42", "2", upstream_ref=upstream,
                                          revision=revision, minimum_version="18.5")
                index = json.loads((images / "rock5b-ota.json").read_text())
                self.assertEqual(index, {
                    "schema": 1, "channel": "stable", "board": "rock5b", "compatible": "haos-rock5b",
                    "version": version, "upstream_ref": upstream, "revision": revision,
                    "release_tag": f"rock5b-{upstream}-r{revision}", "minimum_version": "18.5",
                    "source_major": int(upstream.split(".")[0]),
                    "bundle": {"name": f"{basename}.raucb", "size": bundle.stat().st_size,
                               "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest()}})
                self.assertIs(type(index["revision"]), int)
                self.assertIs(type(index["bundle"]["size"]), int)
                self.assertRegex(index["bundle"]["sha256"], r"^[0-9a-f]{64}$")
                originals = [f"{basename}.img.xz", f"{basename}.raucb", "build-info.txt", "rock5b-ota.json"]
                self.verify_manifest(images, "SHA256SUMS.rock5b", originals)
                self.assertEqual({p.name for p in images.iterdir() if p.is_file()},
                                 set(originals) | {"SHA256SUMS.rock5b"})
                channel = images / "channel"
                rolling = [outputs[key] for key in ("channel_image", "channel_bundle", "channel_info")]
                self.verify_manifest(channel, outputs["channel_sums"], rolling)
                self.assertEqual({p.name for p in channel.iterdir()}, set(outputs.values()))
                self.assertNotIn("rock5b-ota.json", (channel / outputs["channel_sums"]).read_text())

    def test_legacy_fake_and_dev_basenames_do_not_implicitly_generate_an_index(self):
        for basename in (BASENAME, "haos_rock5b-fake", "haos_rock5b-18.5.dev123", "haos_rock5b-18.5.0.1"):
            with self.subTest(basename=basename):
                images = self.make_images(basename, basename)
                release.prepare(images, basename, "42", "1")
                self.assertFalse((images / "rock5b-ota.json").exists())
                self.assertFalse((images / "channel/rock5b-ota.json").exists())
                self.verify_manifest(images, "SHA256SUMS.rock5b",
                                     [f"{basename}.img.xz", f"{basename}.raucb", "build-info.txt"])

    def test_stable_context_must_match_basename_and_numeric_policy_before_writes(self):
        basename = "haos_rock5b-18.5.0.1"
        images = self.make_images(basename=basename)
        valid = dict(upstream_ref="18.5", revision=1, minimum_version="18.5")
        cases = [{key: value for key, value in valid.items() if key != missing} for missing in valid]
        cases.extend(dict(valid, upstream_ref=ref) for ref in
                     ("main", "18.5.rc1", "18.5.0.1", "18.6", "18.5.1", "65536.5", "18.65536", "18.5.65536"))
        cases.extend(dict(valid, revision=revision) for revision in (0, -1, 2, 65536, True, "01", "1\n"))
        cases.extend(dict(valid, minimum_version=minimum) for minimum in
                     ("18.6", "18.5.1", "18.5.0.2", "19.0", "18.5.rc1", "018.5", "18.65536", "18.5.0.0",
                      "18.5.0.1.1", "18.5\n", "https://untrusted.example/18.5", ""))
        before = snapshot(images)
        for context in cases:
            with self.subTest(context=context), self.assertRaises(ValueError):
                release.prepare(images, basename, "42", "1", **context)
            self.assertEqual(snapshot(images), before)
        for old in (BASENAME, "haos_rock5b-18.5.dev123"):
            old_images = self.make_images(old, old)
            before = snapshot(old_images)
            with self.assertRaisesRegex(ValueError, "basename does not match"):
                release.prepare(old_images, old, "42", "1", **valid)
            self.assertEqual(snapshot(old_images), before)

    def test_minimum_version_allows_older_or_equal_numeric_entry_points(self):
        for minimum in ("17.9", "18.4.9", "18.5", "18.5.0", "18.5.0.1"):
            images = self.make_images(minimum, "haos_rock5b-18.5.0.1")
            release.prepare(images, "haos_rock5b-18.5.0.1", "42", "1", upstream_ref="18.5",
                            revision=1, minimum_version=minimum)
            self.assertEqual(json.loads((images / "rock5b-ota.json").read_text())["minimum_version"], minimum)

    def test_bundle_mutation_during_copy_is_rejected_before_index_and_checksums(self):
        from unittest.mock import patch

        basename = "haos_rock5b-18.5.0.1"
        images = self.make_images(basename=basename)
        copyfile = release.shutil.copyfile

        def copy_and_mutate(source, target):
            copyfile(source, target)
            if source.name.endswith(".raucb"):
                source.write_bytes(b"different TEST bundle after copying")

        with patch.object(release.shutil, "copyfile", side_effect=copy_and_mutate):
            with self.assertRaisesRegex(ValueError, "changed during copying"):
                release.prepare(images, basename, "42", "1", upstream_ref="18.5", revision=1,
                                minimum_version="18.5")
        self.assertFalse((images / "rock5b-ota.json").exists())
        self.assertFalse((images / "SHA256SUMS.rock5b").exists())

    def test_existing_index_and_unsafe_checksum_are_never_followed_or_overwritten(self):
        basename = "haos_rock5b-18.5.0.1"
        for context in ({}, dict(upstream_ref="18.5", revision=1, minimum_version="18.5")):
            for name in ("rock5b-ota.json", "SHA256SUMS.rock5b"):
                for kind in ("file", "directory", "symlink", "dangling-link"):
                    if name == "SHA256SUMS.rock5b" and kind == "file":
                        continue
                    with self.subTest(context=context, name=name, kind=kind), tempfile.TemporaryDirectory() as tmp:
                        self.base = Path(tmp)
                        images = self.make_images(basename=basename)
                        outside = self.base / "retained-file"
                        outside.write_text("must not be overwritten")
                        path = images / name
                        if kind == "file":
                            path.write_text("retained index")
                        elif kind == "directory":
                            path.mkdir()
                        else:
                            path.symlink_to(outside if kind == "symlink" else "missing")
                        before = snapshot(images)
                        with self.assertRaises(ValueError):
                            release.prepare(images, basename, "42", "1", **context)
                        self.assertEqual(snapshot(images), before)
                        self.assertEqual(outside.read_text(), "must not be overwritten")

    def test_invalid_basenames_and_identifiers_are_rejected_without_writes(self):
        images = self.make_images()
        cases = [(value, "42", "1") for value in
                 ("", "rock5b-18.5", "haos_rock5b-", "haos_rock5b-.18.5", "../haos_rock5b-18.5",
                  "haos_rock5b-18/5", "haos_rock5b-18.5\n", "haos_rock5b-18.5;exit 0")]
        for value in ("", "-1", "1.2", "1/2", "1\n", "1;exit 0", "one"):
            cases.extend(((BASENAME, value, "1"), (BASENAME, "42", value)))
        before = snapshot(images)
        for basename, run_id, attempt in cases:
            with self.subTest(basename=basename, run_id=run_id, attempt=attempt):
                with self.assertRaises(ValueError):
                    release.prepare(images, basename, run_id, attempt)
                self.assertEqual(snapshot(images), before)

    def test_unsafe_empty_or_missing_sources_are_rejected_before_creating_channel(self):
        names = (f"{BASENAME}.img.xz", f"{BASENAME}.raucb", "build-info.txt")
        for index, name in enumerate(names):
            for kind in ("missing", "empty", "directory", "symlink", "dangling-link"):
                with self.subTest(name=name, kind=kind):
                    images = self.make_images(f"images-{index}-{kind}")
                    source = images / name
                    source.unlink()
                    if kind == "empty":
                        source.touch()
                    elif kind == "directory":
                        source.mkdir()
                    elif kind in ("symlink", "dangling-link"):
                        source.symlink_to(names[(index + 1) % len(names)] if kind == "symlink" else "missing")
                    before = snapshot(images)
                    with self.assertRaisesRegex(ValueError, "Missing or unsafe release artifact"):
                        release.prepare(images, BASENAME, "42", "1")
                    self.assertEqual(snapshot(images), before)
                    self.assertFalse((images / "channel").exists())

    def test_existing_channel_directory_or_link_and_checksum_are_untouched(self):
        for kind in ("directory", "symlink"):
            with self.subTest(kind=kind):
                images = self.make_images(f"images-{kind}")
                channel = images / "channel"
                if kind == "directory":
                    channel.mkdir()
                else:
                    outside = self.base / "existing-channel"
                    outside.mkdir()
                    channel.symlink_to(outside, target_is_directory=True)
                (channel / "retained-asset").write_text("existing release must survive")
                (images / "SHA256SUMS.rock5b").write_text("existing checksum must survive")
                before, channel_before = snapshot(images), snapshot(channel)
                with self.assertRaises(FileExistsError):
                    release.prepare(images, BASENAME, "42", "1")
                self.assertEqual(snapshot(images), before)
                self.assertEqual(snapshot(channel), channel_before)

    def test_written_stable_index_is_validated_against_bundle_before_checksums(self):
        from unittest.mock import patch

        basename = "haos_rock5b-18.5.0.1"
        images = self.make_images(basename=basename)
        dumps = json.dumps

        def corrupt_index(value, **kwargs):
            value = dict(value, version="18.5.0.2")
            return dumps(value, **kwargs)

        with patch.object(release.json, "dumps", side_effect=corrupt_index):
            with self.assertRaisesRegex(ValueError, "does not match"):
                release.prepare(images, basename, "42", "1", upstream_ref="18.5", revision=1,
                                minimum_version="18.5")
        self.assertFalse((images / "SHA256SUMS.rock5b").exists())
        self.assertFalse((images / "channel/SHA256SUMS.rock5b.42.1").exists())

    def test_cli_stable_flags_preserve_rolling_outputs_and_fail_closed_on_partial_context(self):
        basename = "haos_rock5b-18.5.1.1"
        images = self.make_images(basename=basename)
        output = self.base / "github-output"
        output.write_text("")
        command = (sys.executable, str(SCRIPTS / "prepare-rock5b-release.py"), str(images), basename, "42", "2")
        result = run(*command, "--upstream-ref", "18.5.1", "--revision", "1",
                     env=environment(GITHUB_OUTPUT=str(output)))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_text(), "")
        self.assertFalse((images / "rock5b-ota.json").exists())
        self.assertFalse((images / "channel").exists())
        result = run(*command, "--upstream-ref", "18.5.1", "--revision", "1", "--minimum-version", "18.5",
                     env=environment(GITHUB_OUTPUT=str(output)))
        self.assertEqual(result.returncode, 0, result.stderr)
        mapping = json.loads(result.stdout)
        self.assertEqual(set(mapping), {"channel_image", "channel_bundle", "channel_info", "channel_sums"})
        self.assertEqual(dict(line.split("=", 1) for line in output.read_text().splitlines()), mapping)
        index = json.loads((images / "rock5b-ota.json").read_text())
        self.assertEqual(index["version"], "18.5.1.1")
        self.assertEqual(index["bundle"]["name"], f"{basename}.raucb")
        self.verify_manifest(images, "SHA256SUMS.rock5b",
                             [f"{basename}.img.xz", f"{basename}.raucb", "build-info.txt", "rock5b-ota.json"])

    def test_cli_emits_the_exact_asset_mapping_to_github_output(self):
        images = self.make_images()
        output = self.base / "github-output"
        output.write_text("previous=retained\n")
        result = run(sys.executable, str(SCRIPTS / "prepare-rock5b-release.py"), str(images),
                     BASENAME, "42", "2", env=environment(GITHUB_OUTPUT=str(output)))
        self.assertEqual(result.returncode, 0, result.stderr)
        mapping = json.loads(result.stdout)
        self.assertEqual(dict(line.split("=", 1) for line in output.read_text().splitlines()),
                         dict(previous="retained", **mapping))
        self.assertEqual(mapping["channel_sums"], "SHA256SUMS.rock5b.42.2")


class SigningOrchestrationTests(TestCertificates, TemporaryTree):
    """Tests use a trusted RAUC stub, not real RAUC bundle acceptance."""

    def setUp(self):
        super().setUp()
        self.images = self.base / "images"
        payload = self.images / "rauc-payload"
        payload.mkdir(parents=True)
        (self.images / f"{BASENAME}.img.xz").write_bytes(b"TEST compressed image fixture")
        (self.images / "build-info.txt").write_text("source=TEST fixture\n")
        for name in ("rauc-keyring.pem", "rauc-intermediate.pem"):
            (self.images / name).write_text(self.public_certificate)
        for name in ("spl.img", "boot.vfat", "kernel.img", "rootfs.img"):
            (payload / name).write_bytes((name + " TEST image fixture").encode())
        (payload / "manifest.raucm").write_text(MANIFEST)
        (payload / "hook").write_text('#!/bin/bash\nprintf "executed" > "$HOOK_EXECUTED"\n')
        (payload / "hook").chmod(0o600)
        self.runner = self.base / "runner"
        self.runner.mkdir()
        self.process_temp = self.base / "process-temp"
        self.process_temp.mkdir()
        self.log = self.base / "rauc-invocations.jsonl"
        self.hook_marker = self.base / "hook-executed"
        self.trusted_bin = self.base / "trusted-bin"
        self.trusted_bin.mkdir()
        stub = self.trusted_bin / "rauc"
        stub.write_text(f"#!{sys.executable}\n" + '''import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
log = Path(os.environ["RAUC_STUB_LOG"])
previous = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
record = {"args": args, "secret_environment": [name for name in
          ("RAUC_PRIVATE_KEY", "RAUC_CERTIFICATE") if name in os.environ]}
for argument in args:
    for option in ("key", "cert"):
        if argument.startswith(f"--{option}="):
            path = Path(argument.split("=", 1)[1])
            record[option + "_path"] = str(path)
            record[option + "_exists"] = path.is_file()
            record[option + "_mode"] = path.stat().st_mode & 0o777 if path.exists() else None
with log.open("a") as stream:
    stream.write(json.dumps(record) + "\\n")
fail = os.environ.get("RAUC_STUB_FAIL", "")
if "bundle" in args:
    Path(args[-1]).write_bytes(b"DUMMY TEST RAUC bundle; not accepted by real RAUC")
    if fail == "bundle":
        sys.exit(21)
elif "info" in args:
    info_number = 1 + sum("info" in entry["args"] for entry in previous)
    if fail == f"info-{info_number}":
        sys.exit(22)
elif args == ["--version"]:
    print("rauc TEST stub; not real RAUC")
else:
    sys.exit(23)
''')
        stub.chmod(0o755)

    def sign(self, basename=BASENAME, fail="", images=None):
        env = environment(RAUC_CERTIFICATE=self.public_certificate, RAUC_PRIVATE_KEY=self.test_private_key,
                          RUNNER_TEMP=str(self.runner), TMPDIR=str(self.process_temp),
                          RAUC_STUB_LOG=str(self.log), RAUC_STUB_FAIL=fail,
                          HOOK_EXECUTED=str(self.hook_marker))
        env["PATH"] = f"{self.trusted_bin}:/usr/bin:/bin"
        return run("bash", str(SCRIPTS / "sign-rock5b-bundle.sh"), str(images or self.images),
                   basename, env=env)

    def invocations(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def assert_cleaned_and_no_hook(self):
        self.assertEqual(list(self.runner.iterdir()), [])
        self.assertEqual(list(self.process_temp.iterdir()), [])
        self.assertFalse(self.hook_marker.exists())
        for invocation in self.invocations():
            self.assertEqual(invocation["secret_environment"], [])
            for option in ("key", "cert"):
                if path := invocation.get(option + "_path"):
                    self.assertFalse(Path(path).exists())

    def assert_rejected_before_rauc(self, **values):
        before = snapshot(self.images)
        result = self.sign(**values)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.invocations(), [])
        self.assertEqual(snapshot(self.images), before)
        self.assert_cleaned_and_no_hook()

    def test_success_uses_only_runner_keys_unsets_secrets_and_never_executes_payload_hook(self):
        result = self.sign()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.invocations()
        self.assertEqual(len(calls), 4)
        key, cert = calls[0]["key_path"], calls[0]["cert_path"]
        self.assertEqual(Path(key).parent, Path(cert).parent)
        self.assertEqual(Path(key).parent.parent, self.runner)
        self.assertTrue(calls[0]["key_exists"])
        self.assertTrue(calls[0]["cert_exists"])
        self.assertEqual(calls[0]["key_mode"], 0o600)
        self.assertEqual(calls[0]["cert_mode"], 0o644)
        bundle = str(self.images / f"{BASENAME}.raucb")
        self.assertEqual(calls[0]["args"], [f"--cert={cert}", f"--key={key}",
                         f"--intermediate={self.images / 'rauc-intermediate.pem'}",
                         f"--keyring={self.images / 'rauc-keyring.pem'}", "bundle",
                         str(self.images / "rauc-payload"), bundle])
        self.assertEqual(calls[1]["args"], [f"--keyring={cert}", "info", bundle])
        self.assertEqual(calls[2]["args"], [f"--keyring={self.images / 'rauc-keyring.pem'}", "info", bundle])
        self.assertEqual(calls[3]["args"], ["--version"])
        self.assertEqual((self.images / f"{BASENAME}.raucb").read_bytes(),
                         b"DUMMY TEST RAUC bundle; not accepted by real RAUC")
        self.assertEqual((self.images / "build-info.txt").read_text(),
                         "source=TEST fixture\nrauc_signer=rauc TEST stub; not real RAUC\n")
        self.assertEqual((self.images / "rauc-payload/hook").stat().st_mode & 0o777, 0o755)
        self.assert_cleaned_and_no_hook()

    def test_bundle_and_each_info_failure_remove_keys_and_stop_before_provenance(self):
        for failure, expected_commands in (("bundle", ["bundle"]),
                                           ("info-1", ["bundle", "info"]),
                                           ("info-2", ["bundle", "info", "info"])):
            with self.subTest(failure=failure):
                self.setUp()
                info = (self.images / "build-info.txt").read_bytes()
                result = self.sign(fail=failure)
                self.assertNotEqual(result.returncode, 0)
                calls = self.invocations()
                self.assertEqual([next(command for command in ("bundle", "info") if command in call["args"])
                                  for call in calls], expected_commands)
                self.assertTrue(calls[0]["key_exists"])
                self.assertEqual((self.images / "build-info.txt").read_bytes(), info)
                self.assert_cleaned_and_no_hook()

    def test_untrusted_public_keyring_is_rejected_before_rauc_and_keys_are_removed(self):
        (self.images / "rauc-keyring.pem").write_bytes((self.certificates / "untrusted.crt").read_bytes())
        self.assert_rejected_before_rauc()

    def test_extra_inputs_and_payload_files_are_rejected_before_rauc(self):
        for directory in ("", "rauc-payload"):
            for name in ("key.pem", "host", "unexpected-script.sh"):
                with self.subTest(directory=directory, name=name):
                    self.setUp()
                    path = self.images / directory / name
                    if name == "host":
                        path.mkdir()
                    else:
                        path.write_text("unexpected TEST input")
                    self.assert_rejected_before_rauc()

    def test_symlinks_at_every_input_level_are_rejected_before_rauc(self):
        names = [f"{BASENAME}.img.xz", "build-info.txt", "rauc-keyring.pem", "rauc-intermediate.pem"]
        names += [f"rauc-payload/{name}" for name in sorted(PAYLOAD_NAMES)]
        for name in names:
            for dangling in (False, True):
                with self.subTest(name=name, dangling=dangling):
                    self.setUp()
                    path = self.images / name
                    target = self.base / "symlink-target"
                    if not dangling:
                        target.write_bytes(path.read_bytes())
                    path.unlink()
                    path.symlink_to(target)
                    self.assert_rejected_before_rauc()
        for directory in ("images", "rauc-payload"):
            with self.subTest(directory=directory):
                self.setUp()
                path = self.images if directory == "images" else self.images / directory
                moved = self.base / "moved-directory"
                path.rename(moved)
                path.symlink_to(moved, target_is_directory=True)
                self.assert_rejected_before_rauc()

    def test_empty_or_missing_inputs_are_rejected_before_rauc(self):
        names = [f"{BASENAME}.img.xz", "build-info.txt", "rauc-keyring.pem", "rauc-intermediate.pem"]
        names += [f"rauc-payload/{name}" for name in sorted(PAYLOAD_NAMES)]
        for name in names:
            for kind in ("empty", "missing"):
                with self.subTest(name=name, kind=kind):
                    self.setUp()
                    path = self.images / name
                    path.unlink()
                    if kind == "empty":
                        path.touch()
                    self.assert_rejected_before_rauc()

    def test_malformed_or_policy_changing_manifests_are_rejected_before_rauc(self):
        cases = ["not an INI manifest\n", MANIFEST + "[update]\nversion=18.5\n",
                 "[DEFAULT]\nextra=untrusted\n" + MANIFEST,
                 MANIFEST.replace("compatible=haos-rock5b", "compatible=haos-other"),
                 MANIFEST.replace("format=verity", "format=plain"),
                 MANIFEST.replace("filename=rootfs.img", "filename=../../rootfs.img"),
                 MANIFEST.replace("hooks=install-check;", "hooks=install-check;post-install;"),
                 MANIFEST.replace("filename=kernel.img\n", ""),
                 MANIFEST.replace("version=18.5", "version=18.5\nextra=untrusted"),
                 MANIFEST + "[image.extra]\nfilename=extra.img\n"]
        for index, manifest in enumerate(cases):
            with self.subTest(case=index):
                self.setUp()
                (self.images / "rauc-payload/manifest.raucm").write_text(manifest)
                self.assert_rejected_before_rauc()

    def test_mismatched_version_and_invalid_basename_are_rejected_before_rauc(self):
        (self.images / "rauc-payload/manifest.raucm").write_text(MANIFEST.replace("version=18.5", "version=18.6"))
        self.assert_rejected_before_rauc()
        for basename in ("haos_rock5b-", "../haos_rock5b-18.5", "haos_rock5b-18/5", "haos_rock5b-18.5\n"):
            with self.subTest(basename=basename):
                self.assert_rejected_before_rauc(basename=basename)


def workflow_structure():
    workflow = (ROOT / ".github/workflows/rock5b-image-build.yml").read_text()
    prefix, jobs_text = workflow.split("\njobs:\n", 1)
    starts = list(re.finditer(r"(?m)^  ([\w-]+):\s*$", jobs_text))
    jobs = {}
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(jobs_text)
        block = jobs_text[match.end():end]
        header, steps_text = block.split("    steps:\n", 1)
        steps = re.split(r"(?m)(?=^      - name: )", steps_text)
        jobs[match[1]] = (header, [step for step in steps if step.strip()])
    return workflow, prefix, jobs


def step_named(steps, name):
    return next(step for step in steps if step.startswith(f"      - name: {name}\n"))


def block_paths(step, field):
    match = re.search(rf"(?m)^          {field}: \|\n((?:            [^\n]+\n)+)", step)
    return [line.strip() for line in match[1].splitlines()]


class SigningWorkflowTests(unittest.TestCase):
    def test_private_environment_is_scoped_only_to_the_separate_signing_step(self):
        workflow, prefix, jobs = workflow_structure()
        self.assertRegex(prefix, r"(?m)^permissions:\n  contents: read$")
        private_steps = []
        for job, (header, steps) in jobs.items():
            self.assertNotIn("RAUC_PRIVATE_KEY", header)
            for step in steps:
                if "RAUC_PRIVATE_KEY" in step:
                    private_steps.append((job, step.splitlines()[0]))
                    self.assertIn("        env:\n", step)
                    self.assertIn("          RAUC_PRIVATE_KEY: ${{ secrets.RAUC_PRIVATE_KEY }}", step)
        self.assertEqual(private_steps, [("sign-and-publish", "      - name: Sign and verify the OTA bundle")])
        self.assertEqual(workflow.count("secrets.RAUC_PRIVATE_KEY"), 1)
        build_header, build_steps = jobs["build"]
        self.assertNotRegex(build_header, r"\bwrite\b")
        if "permissions:" in build_header:
            self.assertRegex(build_header, r"permissions:\n      contents: read")
        self.assertNotIn("RAUC_PRIVATE_KEY", "".join(build_steps))
        certificate = step_named(build_steps, "Prepare certificate-only unsigned build")
        self.assertIn("RAUC_CERTIFICATE: ${{ secrets.RAUC_CERTIFICATE }}", certificate)
        self.assertIn("prepare-rauc-signing.sh --certificate-only", certificate)
        self.assertIn("prepare-rock5b-unsigned-build.py", certificate)
        self.assertIn("HAOS_DEFER_RAUC_SIGNING=1 make "
                      "HOST_TEMPIO_GO_ENV='GOPROXY=https://proxy.golang.org' ${targets}", "".join(build_steps))
        self.assertNotIn('-e HAOS_DEFER_RAUC_SIGNING', "".join(build_steps))
        self.assertNotIn("secrets.RAUC_PRIVATE_KEY", prefix.split("\nenv:\n", 1)[-1])

    def test_only_fresh_runner_can_publish_after_signing_and_checksum_success(self):
        _, _, jobs = workflow_structure()
        header, steps = jobs["sign-and-publish"]
        self.assertIn("needs: [prepare, build]", header)
        self.assertEqual(re.search(r"(?m)^    if: (.+)$", header)[1],
                         "needs.prepare.outputs.build == 'true' && needs.prepare.outputs.stage == 'full'")
        self.assertIn("runs-on: ubuntu-24.04", header)
        self.assertIn("permissions:\n      contents: write", header)
        self.assertNotIn("always()", header)
        self.assertNotIn("continue-on-error", header + "".join(steps))
        checkout = step_named(steps, "Checkout reviewed signing scripts")
        self.assertIn("ref: ${{ env.OVERLAY_SHA }}", checkout)
        self.assertIn("persist-credentials: false", checkout)
        self.assertNotIn("actions/cache", "".join(steps))
        self.assertNotIn("docker ", "".join(steps))
        tools = step_named(steps, "Install distribution signing tools")
        self.assertIn("apt-get install --no-install-recommends -y rauc squashfs-tools", tools)
        signing = step_named(steps, "Sign and verify the OTA bundle")
        self.assertIn('bash .github/scripts/sign-rock5b-bundle.sh "${IMAGES}" "${IMAGE_BASENAME}"', signing)
        self.assertNotIn("        if:", signing)
        checksums = step_named(steps, "Prepare matching release checksums")
        self.assertNotIn("        if:", checksums)
        publishers = []
        for job, (_, job_steps) in jobs.items():
            for step in job_steps:
                if "softprops/action-gh-release@" in step:
                    publishers.append((job, step))
                    self.assertEqual(job, "sign-and-publish")
                    self.assertLess(steps.index(signing), steps.index(checksums))
                    self.assertLess(steps.index(checksums), steps.index(step))
                    condition = re.search(r"(?m)^        if: (.+)$", step)
                    self.assertTrue(condition is None or condition[1] ==
                                    "env.CHANNEL == 'stable' && steps.publication.outputs.publish == 'true'")
                    self.assertIn("fail_on_unmatched_files: true", step)
                    self.assertIn("overwrite_files: false", step)
        self.assertEqual(len(publishers), 3)
        signed_upload = step_named(steps, "Upload image artifact")
        self.assertLess(steps.index(checksums), steps.index(signed_upload))
        self.assertNotIn("        if:", signed_upload)

    def test_retried_signer_uses_current_attempt_without_overwriting_history(self):
        _, _, jobs = workflow_structure()
        build_header, _ = jobs["build"]
        header, steps = jobs["sign-and-publish"]
        self.assertIn("history_prefix: ${{ steps.version.outputs.history_prefix }}", build_header)
        self.assertIn("HISTORY_TAG: ${{ format('{0}.{1}', needs.build.outputs.history_prefix, github.run_attempt) }}", header)
        self.assertNotIn("needs.build.outputs.history_tag", header)
        historical = step_named(steps, "Preserve a historical release")
        self.assertIn("overwrite_files: false", historical)
        guard = step_named(steps, "Check versioned release without overwriting retained assets")
        self.assertIn("resolve-rock5b-release.py --publish-check", guard)
        self.assertLess(steps.index(guard), steps.index(step_named(steps, "Sign and verify the OTA bundle")))

    def test_unsigned_artifact_transfers_only_the_exact_required_inputs(self):
        _, _, jobs = workflow_structure()
        upload = step_named(jobs["build"][1], "Upload unsigned signing payload")
        expected = ["/mnt/output/images/haos_rock5b-*.img.xz",
                    "/mnt/output/images/rauc-payload/manifest.raucm",
                    "/mnt/output/images/rauc-payload/hook",
                    "/mnt/output/images/rauc-payload/spl.img",
                    "/mnt/output/images/rauc-payload/boot.vfat",
                    "/mnt/output/images/rauc-payload/kernel.img",
                    "/mnt/output/images/rauc-payload/rootfs.img",
                    "/mnt/output/images/rauc-keyring.pem",
                    "/mnt/output/images/rauc-intermediate.pem",
                    "/mnt/output/images/build-info.txt"]
        self.assertEqual(block_paths(upload, "path"), expected)
        self.assertIn("if: env.STAGE == 'full'", upload)
        self.assertIn("name: rock5b-unsigned", upload)
        self.assertIn("if-no-files-found: error", upload)
        download = step_named(jobs["sign-and-publish"][1], "Download unsigned signing payload")
        self.assertIn("uses: actions/download-artifact@", download)
        self.assertIn("name: rock5b-unsigned", download)
        self.assertIn("path: ${{ env.IMAGES }}", download)

    def test_channel_paths_use_unique_outputs_and_all_releases_have_matching_manifests(self):
        _, _, jobs = workflow_structure()
        steps = jobs["sign-and-publish"][1]
        checksums = step_named(steps, "Prepare matching release checksums")
        self.assertIn('"${GITHUB_RUN_ID}" "${GITHUB_RUN_ATTEMPT}"', checksums)
        self.assertIn('(cd "${IMAGES}" && sha256sum -c SHA256SUMS.rock5b)', checksums)
        self.assertIn('sha256sum -c "SHA256SUMS.rock5b.${GITHUB_RUN_ID}.${GITHUB_RUN_ATTEMPT}"', checksums)
        channel = step_named(steps, "Publish the image to the channel release")
        self.assertEqual(block_paths(channel, "files"), [
            "${{ env.IMAGES }}/channel/${{ steps.assets.outputs.channel_image }}",
            "${{ env.IMAGES }}/channel/${{ steps.assets.outputs.channel_bundle }}",
            "${{ env.IMAGES }}/channel/${{ steps.assets.outputs.channel_info }}",
            "${{ env.IMAGES }}/channel/${{ steps.assets.outputs.channel_sums }}"])
        originals = ["${{ env.IMAGES }}/${{ env.IMAGE_BASENAME }}.img.xz",
                     "${{ env.IMAGES }}/${{ env.IMAGE_BASENAME }}.raucb",
                     "${{ env.IMAGES }}/SHA256SUMS.rock5b", "${{ env.IMAGES }}/build-info.txt",
                     "${{ env.CHANNEL == 'stable' && format('{0}/rock5b-ota.json', env.IMAGES) || '' }}"]
        self.assertIn('--upstream-ref "${UPSTREAM_REF}"', checksums)
        self.assertIn('--revision "${ROCK5B_REVISION}"', checksums)
        self.assertIn('--minimum-version "${ROCK5B_OTA_MIN_VERSION}"', checksums)
        for name in ("Preserve a historical release", "Publish the versioned stable release"):
            self.assertEqual(block_paths(step_named(steps, name), "files"), originals)
        self.assertEqual(block_paths(step_named(steps, "Upload image artifact"), "path"), originals)


if __name__ == "__main__":
    unittest.main()
