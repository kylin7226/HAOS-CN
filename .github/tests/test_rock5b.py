import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
PATCHES = ROOT / "buildroot-external/board/radxa/rock5b/patches/linux"


def run(*args, **kwargs):
    return subprocess.run(args, text=True, capture_output=True, **kwargs)


class SigningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.temp.name)
        for name, days in (("stable", "1000"), ("other", "1000"), ("short", "1")):
            result = run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                         "-days", days, "-subj", "/CN=RAUC test/",
                         "-keyout", str(cls.base / f"{name}.key"),
                         "-out", str(cls.base / f"{name}.crt"))
            if result.returncode:
                raise RuntimeError(result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def sign(self, cert, key, output):
        env = dict(os.environ, RAUC_CERTIFICATE=cert, RAUC_PRIVATE_KEY=key)
        return run("bash", str(ROOT / ".github/scripts/prepare-rauc-signing.sh"),
                   str(output), env=env)

    def test_full_pem_body_and_escaped_newlines(self):
        cert = (self.base / "stable.crt").read_text()
        key = (self.base / "stable.key").read_text()
        body = lambda value: "\n".join(value.splitlines()[1:-1])
        for c, k in ((cert, key), (body(cert), body(key)),
                     (cert.replace("\n", r"\n"), key.replace("\n", r"\n"))):
            with self.subTest(format=c[:24]), tempfile.TemporaryDirectory() as tmp:
                result = self.sign(c, k, tmp)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                output = Path(tmp)
                self.assertEqual((output / "key.pem").stat().st_mode & 0o777, 0o600)
                first = (output / "cert.pem").read_bytes()
                result = self.sign(c, k, tmp)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(first, (output / "cert.pem").read_bytes())

    def test_missing_malformed_mismatched_and_expiring_secrets(self):
        cert = (self.base / "stable.crt").read_text()
        key = (self.base / "stable.key").read_text()
        cases = [("", ""), (cert, ""), ("", key), ("invalid", key),
                 (cert, "invalid"), (cert, (self.base / "other.key").read_text()),
                 ((self.base / "short.crt").read_text(),
                  (self.base / "short.key").read_text())]
        for index, (c, k) in enumerate(cases):
            with self.subTest(case=index), tempfile.TemporaryDirectory() as tmp:
                result = self.sign(c, k, tmp)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((Path(tmp) / "key.pem").exists())
                self.assertFalse((Path(tmp) / "cert.pem").exists())

    def test_certificate_only_does_not_need_or_install_private_material(self):
        cert = (self.base / "stable.crt").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, RAUC_CERTIFICATE=cert)
            env.pop("RAUC_PRIVATE_KEY", None)
            result = run("bash", str(ROOT / ".github/scripts/prepare-rauc-signing.sh"),
                         "--certificate-only", tmp, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((Path(tmp) / "cert.pem").stat().st_mode & 0o777, 0o644)
            self.assertFalse((Path(tmp) / "key.pem").exists())
            (Path(tmp) / "cert.pem").unlink()
            for kind in ("file", "symlink"):
                with self.subTest(kind=kind):
                    key = Path(tmp) / "key.pem"
                    if kind == "file":
                        key.write_text("must remain untouched")
                    else:
                        key.symlink_to("absent-key")
                    result = run("bash", str(ROOT / ".github/scripts/prepare-rauc-signing.sh"),
                                 "--certificate-only", tmp, env=env)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((Path(tmp) / "cert.pem").exists())
                    key.unlink()

    def test_shell_tracing_does_not_expose_test_private_key(self):
        cert = (self.base / "stable.crt").read_text()
        key = (self.base / "stable.key").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            result = run("bash", "-x", str(ROOT / ".github/scripts/prepare-rauc-signing.sh"),
                         tmp, env=dict(os.environ, RAUC_CERTIFICATE=cert, RAUC_PRIVATE_KEY=key))
            self.assertEqual(result.returncode, 0, result.stderr)
            for line in key.splitlines()[1:-1]:
                self.assertNotIn(line, result.stdout + result.stderr)


class PackagingTests(unittest.TestCase):
    def test_package_hash_names(self):
        packages = ROOT / "buildroot-external/package"
        for name in ("librga", "librknnrt", "rknpu", "rockchip-mpp", "ffmpeg-rockchip"):
            with self.subTest(package=name):
                self.assertFalse((packages / name / ".hash").exists())
                entries = [line.split() for line in
                           (packages / name / f"{name}.hash").read_text().splitlines()
                           if line.startswith("sha256 ")]
                self.assertTrue(entries)
                for _, digest, _ in entries:
                    self.assertRegex(digest, r"^[0-9a-f]{64}$")
                mk = (packages / name / f"{name}.mk").read_text()
                prefix = name.upper().replace("-", "_")
                version = re.search(rf"^{prefix}_VERSION = (.+)$", mk, re.M)[1]
                source = re.search(rf"^{prefix}_SOURCE = (.+)$", mk, re.M)
                expected = source[1] if source else f"{name}-{version}.tar.gz"
                self.assertIn(expected, [entry[2] for entry in entries])

    def test_firmware_and_optional_runtime(self):
        config = (ROOT / "buildroot-external/configs/rock5b_defconfig").read_text()
        self.assertIn("BR2_PACKAGE_LINUX_FIRMWARE_ARM_MALI_CSF=y", config)
        self.assertIn("BR2_PACKAGE_LINUX_FIRMWARE_RTL_8169=y", config)
        self.assertNotIn("BR2_PACKAGE_LIBRKNNRT=y", config)
        self.assertNotIn("select BR2_PACKAGE_LIBRKNNRT",
                         (ROOT / "buildroot-external/package/rknpu/Config.in").read_text())

    def test_media_build_dependencies_and_required_components(self):
        packages = ROOT / "buildroot-external/package"
        for name in ("ffmpeg-rockchip", "rockchip-mpp", "librga"):
            with self.subTest(package=name):
                config = (packages / name / "Config.in").read_text()
                for symbol in ("BR2_INSTALL_LIBSTDCPP", "BR2_TOOLCHAIN_HAS_THREADS", "!BR2_STATIC_LIBS"):
                    self.assertIn(f"depends on {symbol}", config)
        ffmpeg = (packages / "ffmpeg-rockchip/ffmpeg-rockchip.mk").read_text()
        for option in ("--disable-autodetect", '--host-cc="$(HOSTCC)"', "--disable-stripping", "--fatal-warnings",
                       "--enable-pthreads", "--enable-zlib", "--enable-rkmpp", "--enable-rkrga",
                       "--enable-decoder=h264_rkmpp,hevc_rkmpp,vp9_rkmpp,av1_rkmpp",
                       "--enable-encoder=h264_rkmpp,hevc_rkmpp,mjpeg_rkmpp", "--enable-filter=scale_rkrga,vpp_rkrga"):
            self.assertIn(option, ffmpeg)
        dependencies = re.search(r"^FFMPEG_ROCKCHIP_DEPENDENCIES = (.+)$", ffmpeg, re.M)[1].split()
        self.assertEqual(set(dependencies), {"rockchip-mpp", "librga", "libdrm", "zlib", "host-pkgconf"})
        mpp = (packages / "rockchip-mpp/rockchip-mpp.mk").read_text()
        self.assertNotIn("-DENABLE_STATIC=", mpp)
        self.assertIn("-DBUILD_TEST=OFF", mpp)
        self.assertIn("ROCKCHIP_MPP_BUILD_OPTS = --target rockchip_mpp", mpp)

    def test_mpp_install_preserves_soname_without_static_or_legacy_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            build = base / "mpp-source"
            (build / "mpp").mkdir(parents=True)
            (build / "inc").mkdir()
            (build / "inc/rk_mpi.h").write_text("header")
            (build / "rockchip_mpp.pc").write_text("Version: 1.3.10\n")
            for name in ("librockchip_mpp.so.0", "librockchip_mpp.a", "librockchip_vpu.so.0"):
                (build / "mpp" / name).write_bytes(b"ELF")
            (build / "mpp/librockchip_mpp.so.1").symlink_to("librockchip_mpp.so.0")
            (build / "mpp/librockchip_mpp.so").symlink_to("librockchip_mpp.so.1")
            mk = base / "Makefile"
            mk.write_text(f"STAGING_DIR = {base / 'staging'}\nTARGET_DIR = {base / 'target'}\n"
                          f"ROCKCHIP_MPP_BUILDDIR = {build}\nINSTALL = install\n"
                          f"include {ROOT}/buildroot-external/package/rockchip-mpp/rockchip-mpp.mk\n"
                          f"{build}/install-test:\n\t$(ROCKCHIP_MPP_INSTALL_STAGING_CMDS)\n\t$(ROCKCHIP_MPP_INSTALL_TARGET_CMDS)\n")
            result = run("make", "--no-print-directory", "-f", str(mk))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for tree in ("staging", "target"):
                library = base / tree / "usr/lib"
                self.assertEqual(sorted(p.name for p in library.glob("lib*")),
                                 ["librockchip_mpp.so", "librockchip_mpp.so.0", "librockchip_mpp.so.1"])
                self.assertEqual(os.readlink(library / "librockchip_mpp.so"), "librockchip_mpp.so.1")
            self.assertTrue((base / "staging/usr/include/rockchip/rk_mpi.h").is_file())
            self.assertFalse((base / "target/usr/include").exists())

    def test_runtime_extract_uses_package_cache_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dl = base / "dl/librknnrt"
            dl.mkdir(parents=True)
            names = ("librknnrt.so", "rknn_api.h", "rknn_custom_op.h",
                     "rknn_matmul_api.h", "LICENSE")
            for name in names:
                (dl / name).write_text(name)
            mk = base / "Makefile"
            mk.write_text(f"DL_DIR = {base / 'dl'}\nLIBRKNNRT_DL_DIR = {dl}\n"
                          f"include {ROOT}/buildroot-external/package/librknnrt/librknnrt.mk\n"
                          f"{base}/extracted/.stamp_extracted:\n\t$(LIBRKNNRT_EXTRACT_CMDS)\n")
            result = run("make", "--no-print-directory", "-f", str(mk))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            extracted = base / "extracted"
            self.assertEqual(sorted(p.name for p in extracted.rglob("*") if p.is_file()),
                             sorted(names))
            (dl / "librknnrt.so").unlink()
            result = run("make", "--no-print-directory", "-B", "-f", str(mk))
            self.assertNotEqual(result.returncode, 0)


class PatchSeriesTests(unittest.TestCase):
    # Patches of this port itself, applied after the vendored ysp series.
    OWN_PATCHES = ["rock5b-0001-ASoC-rate-limit-the-error-message-of-snd_soc_ret.patch",
                   "rock5b-0002-video-rockchip-rga-backport-1.3.13-for-RK3588.patch",
                   "rock5b-0003-media-rockchip-add-rk3588-vepu2-jpeg.patch",
                   "rock5b-0004-video-rockchip-rga-preflight-dma32-staging.patch",
                   "rock5b-0005-ALSA-rate-limit-the-unknown-ELD-version-message.patch",
                   "rock5b-0006-dma-buf-heap-add-system-uncached-heap.patch"]

    def test_vendored_series_is_complete_and_in_order(self):
        patches = sorted(PATCHES.iterdir())
        self.assertEqual([p.name for p in patches if p.suffix != ".patch"], ["README"])
        self.assertEqual([p.name for p in patches
                          if p.suffix == ".patch"
                          and not p.name.startswith("rk3588-fwport-")], self.OWN_PATCHES)
        for name in self.OWN_PATCHES:
            self.assertIsNone(re.search(r"^Subject: \[PATCH \d+/\d+\]", (PATCHES / name).read_text(), re.M), name)
        series = [p for p in patches if p.name.startswith("rk3588-fwport-")]
        numbers = []
        for patch in series:
            match = re.fullmatch(r"rk3588-fwport-(\d{4})-.+\.patch", patch.name)
            self.assertIsNotNone(match, patch.name)
            subject = re.search(r"^Subject: \[PATCH (\d+)/(\d+)\]", patch.read_text(), re.M)
            self.assertIsNotNone(subject, patch.name)
            self.assertEqual(int(subject[1]), int(match[1]), patch.name)
            self.assertEqual(int(match[1]), len(numbers) + 1, patch.name)
            self.assertEqual(int(subject[2]), 109, patch.name)
            numbers.append(patch.name)
        self.assertEqual(len(numbers), 109)

    def test_board_config_symbols_exist_in_the_series(self):
        defined = set()
        for patch in PATCHES.glob("*.patch"):
            defined.update(re.findall(r"^\+(?:menu)?config (\w+)", patch.read_text(), re.M))
        fragment = (ROOT / "buildroot-external/board/radxa/rock5b/kernel.config").read_text()
        for symbol in re.findall(r"^CONFIG_(ROCKCHIP_(?:MPP|RGA|MULTI_RGA)\w*)=", fragment, re.M):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, defined)


def workflow_script(filename, step_name):
    lines = (ROOT / ".github/workflows" / filename).read_text().splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line in (f"      - name: {step_name}", f"      - id: {step_name}"))
    start = next(i for i in range(start, len(lines)) if lines[i] == "        run: |") + 1
    body = []
    for line in lines[start:]:
        if line and not line.startswith("          "):
            break
        body.append(line[10:])
    return "\n".join(body) + "\n"


class WorkflowTests(unittest.TestCase):
    def test_console_launcher_permissions_and_actual_rootfs_gate(self):
        launcher = ROOT / "buildroot-external/rootfs-overlay/usr/sbin/haos-cli"
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o755)
        script = workflow_script("rock5b-image-build.yml", "Audit console launcher")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source/haos-cli"
            target = root / "target/usr/sbin/haos-cli"
            source.parent.mkdir()
            target.parent.mkdir(parents=True)
            source.write_bytes(launcher.read_bytes())
            source.chmod(0o755)
            script = script.replace("buildroot-external/rootfs-overlay/usr/sbin/haos-cli", str(source))
            script = script.replace("/mnt/output", str(root))
            for mode in (None, 0o644, 0o755):
                with self.subTest(target_mode=mode):
                    if mode is not None:
                        target.write_bytes(source.read_bytes())
                        target.chmod(mode)
                    result = run("bash", "-c", script)
                    self.assertEqual(result.returncode, 0 if mode == 0o755 else 1,
                                     result.stdout + result.stderr)
            target.write_text("changed launcher\n")
            result = run("bash", "-c", script)
            self.assertEqual(result.returncode, 1)
            self.assertIn("differs from the reviewed source", result.stdout)
            source.chmod(0o644)
            result = run("bash", "-c", script)
            self.assertEqual(result.returncode, 1)
            self.assertIn("source is not executable", result.stdout)

    def test_host_ota_regex_config_and_actual_elf_dependency_gate(self):
        workflow = (ROOT / ".github/workflows/rock5b-image-build.yml").read_text()
        config = workflow_script("rock5b-image-build.yml", "Audit the resolved Buildroot config")
        self.assertIn("BR2_PACKAGE_ONIGURUMA", config)
        gate_name = "Audit host OTA jq regex dependency"
        self.assertIn(f"      - name: {gate_name}\n        if: env.STAGE == 'full'", workflow)
        script = workflow_script("rock5b-image-build.yml", gate_name)
        self.assertIn("readelf -d", script)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "target/usr/bin/jq"
            library = base / "target/usr/lib/libonig.so.5.0.0"
            binary.parent.mkdir(parents=True)
            library.parent.mkdir(parents=True)
            script = script.replace("/mnt/output", str(base))
            result = run("bash", "-c", script)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("jq executable is missing", result.stdout)
            binary.write_bytes(Path("/bin/true").read_bytes())
            binary.chmod(0o755)
            result = run("gcc", "-shared", "-fPIC", "-x", "c", "-", "-Wl,-soname,libonig.so.5",
                         "-o", str(library), input="int regex_fixture(void) { return 0; }\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            link = library.parent / "libonig.so.5"
            link.symlink_to(library.name)
            result = run("bash", "-c", script)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("lacks the Oniguruma regex dependency", result.stdout)
            result = run("gcc", "-x", "c", "-", "-x", "none", str(library), "-o", str(binary),
                         input="extern int regex_fixture(void); int main(void) { return regex_fixture(); }\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            result = run("bash", "-c", script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            link.unlink()
            result = run("bash", "-c", script)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Oniguruma library is missing", result.stdout)
            link.symlink_to(library.name)
            elf = library.read_bytes()
            library.write_text("not an ELF library")
            result = run("bash", "-c", script)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Oniguruma ELF library is invalid", result.stdout)
            library.write_bytes(elf)
            libjq = library.parent / "libjq.so.1"
            result = run("gcc", "-shared", "-fPIC", "-x", "c", "-", "-x", "none", str(library),
                         "-Wl,-soname,libjq.so.1", "-o", str(libjq),
                         input="extern int regex_fixture(void); int jq_fixture(void) { return regex_fixture(); }\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            result = run("gcc", "-x", "c", "-", "-x", "none", str(libjq),
                         f"-Wl,-rpath-link,{library.parent}", "-o", str(binary),
                         input="extern int jq_fixture(void); int main(void) { return jq_fixture(); }\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            result = run("bash", "-c", script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_module_and_firmware_fail_the_actual_audit(self):
        script = workflow_script("rock5b-image-build.yml", "Assert stage artifacts")
        manager_gate = "python3 .github/scripts/audit-rock5b-manager.py /mnt/output/target /mnt/output/build/buildroot-fs/full_users_table.txt"
        self.assertIn(manager_gate + " || {", script)
        # The manager payload has its own complete rootfs fixture suite.
        script = script.replace(manager_gate, "true")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            files = ["build/linux-test/arch/arm64/boot/Image",
                     "build/linux-test/arch/arm64/boot/dts/rockchip/rk3588-rock-5b.dtb",
                     "build/rknpu-test/rknpu.ko", "images/haos_rock5b-test.img.xz"]
            for name in files:
                path = base / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            symbols = re.search(r"for s in (CONFIG_ROCKCHIP_MPP_SERVICE.*?)\; do",
                                script, re.S)[1].replace("\\\n", " ").split()
            (base / "build/linux-test/.config").write_text(
                "".join(symbol + "=y\n" for symbol in symbols))
            modules = base / "target/lib/modules/test/kernel/drivers"
            modules.mkdir(parents=True)
            script = script.replace("/mnt/output", str(base))
            env = dict(os.environ, STAGE="kernel")
            self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)
            module = modules / "rknpu.ko.xz"
            module.touch()
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("valhall_kbase.ko", result.stdout + result.stderr)
            (modules / "valhall_kbase.ko.xz").touch()
            result = run("bash", "-c", script, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            # The kbase is a module so the rootfs CSF firmware is readable when it
            # probes; a built-in =y in the board fragment would break that.
            frag = base / "kernel.config"
            script = script.replace(
                "kfrag=buildroot-external/board/radxa/rock5b/kernel.config",
                "kfrag=" + str(frag))
            frag.write_text("CONFIG_MALI_VALHALL=y\n")
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("CONFIG_MALI_VALHALL=m", result.stdout + result.stderr)
            frag.write_text("CONFIG_MALI_VALHALL=m\nCONFIG_MALI_CSF_INCLUDE_FW=y\n")
            result = run("bash", "-c", script, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            env["STAGE"] = "full"
            self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)
            firmware = base / "target/usr/lib/firmware/arm/mali/arch10.8/mali_csffw.bin"
            firmware.parent.mkdir(parents=True)
            firmware.touch()
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("rtl8125b-2.fw", result.stdout + result.stderr)
            firmware = base / "target/usr/lib/firmware/rtl_nic/rtl8125b-2.fw"
            firmware.parent.mkdir(parents=True)
            firmware.touch()
            payload = base / "images/rauc-payload"
            payload.mkdir()
            for name in ("manifest.raucm", "hook", "spl.img", "boot.vfat", "kernel.img", "rootfs.img"):
                (payload / name).write_text("payload")
            for name in ("rauc-keyring.pem", "rauc-intermediate.pem"):
                (base / "images" / name).write_text("public certificate")
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Missing Rock 5B host OTA file", result.stdout)
            ota_files = ("sbin/haos-rock5b-update", "sbin/haos-supervisor",
                         "lib/haos-rock5b-update/ota.jq", "lib/haos-rock5b-update/bootstrap.py",
                         "lib/haos-rock5b-update/runtime.py", "lib/haos-rock5b-update/server.py",
                         "lib/haos-rock5b-update/supervisor-run", "lib/systemd/system/haos-rock5b-ota.service",
                         "lib/systemd/system/haos-rock5b-update.service", "lib/systemd/system/haos-rock5b-update.timer")
            overlay = ROOT / "buildroot-external/board/radxa/rock5b/rootfs-overlay/usr"
            for name in ota_files:
                path = base / "target/usr" / name
                source = overlay / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(source.read_bytes())
                path.chmod(source.stat().st_mode & 0o777)
            python = base / "target/usr/bin/python3"
            python.parent.mkdir()
            python.write_text("host Python fixture")
            python.chmod(0o755)
            ota_link = base / "target/usr/lib/systemd/system/multi-user.target.wants/haos-rock5b-ota.service"
            ota_link.parent.mkdir()
            ota_link.symlink_to("../haos-rock5b-ota.service")
            tool = base / "target/usr/sbin/haos-rock5b-update"
            fw_printenv = base / "target/usr/sbin/fw_printenv"
            fw_printenv.write_text("U-Boot environment reader fixture")
            fw_printenv.chmod(0o755)
            timer_link = base / "target/usr/lib/systemd/system/timers.target.wants/haos-rock5b-update.timer"
            timer_link.parent.mkdir()
            timer_link.symlink_to("../haos-rock5b-update.timer")
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("flock is missing", result.stdout)
            flock = base / "target/usr/bin/flock"
            flock.parent.mkdir(exist_ok=True)
            flock.write_text("host OTA lock fixture")
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("flock is missing", result.stdout)
            flock.chmod(0o755)
            result = run("bash", "-c", script, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for name in ota_files + ("bin/python3",):
                with self.subTest(missing=name):
                    path = base / "target/usr" / name
                    hidden = path.with_name(path.name + ".hidden")
                    path.rename(hidden)
                    self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)
                    hidden.rename(path)
            for name in ("bin/python3", "sbin/haos-supervisor", "lib/haos-rock5b-update/supervisor-run"):
                with self.subTest(non_executable=name):
                    path = base / "target/usr" / name
                    mode = path.stat().st_mode & 0o777
                    path.chmod(0o644)
                    self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)
                    path.chmod(mode)
            runtime = base / "target/usr/lib/haos-rock5b-update/runtime.py"
            original_runtime = runtime.read_bytes()
            runtime.write_bytes(original_runtime + b"\n")
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("differs from the reviewed overlay", result.stdout)
            runtime.write_bytes(original_runtime)
            ota_link.unlink()
            ota_link.symlink_to("../haos-rock5b-update.service")
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("verified OS update service is not enabled", result.stdout)
            ota_link.unlink()
            ota_link.symlink_to("../haos-rock5b-ota.service")
            result = run("bash", "-c", script, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            tool.chmod(0o644)
            self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)
            tool.chmod(0o755)
            timer_link.unlink()
            self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)
            timer_link.symlink_to("../haos-rock5b-update.timer")
            (payload / "spl.img").unlink()
            result = run("bash", "-c", script, env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing unsigned OTA payload: spl.img", result.stdout)
            (payload / "spl.img").write_text("payload")
            (base / "images/haos_rock5b-test.raucb").write_text("unexpected signed bundle")
            self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)

    def test_deferred_signing_flag_survives_builder_environment_reset(self):
        script = workflow_script("rock5b-image-build.yml", "Build stage '${{ env.STAGE }}'")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "Makefile").write_text(
                'all:\n\t@test "$(HAOS_DEFER_RAUC_SIGNING)" = 1\n'
                '\t@test "$(HOST_TEMPIO_GO_ENV)" = "GOPROXY=https://proxy.golang.org"\n'
                'host-tempio-source:\n'
                '\t@test "$(HOST_TEMPIO_GO_ENV)" = "GOPROXY=https://proxy.golang.org"\n')
            script = script.replace("cd /build", f'cd "{base}"').replace("/tmp/build.log", str(base / "build.log"))
            reset = '''docker() {
    while [ "$1" != bash ]; do shift; done
    shift
    env -i PATH=/usr/bin:/bin /bin/bash "$@"
}
'''
            result = run("bash", "-c", reset + script,
                         env=dict(os.environ, STAGE="full", BUILD_TREE=tmp))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("finished OK", result.stdout)

    def run_tempio_build(self, stage, download_rc=0, build_rc=0):
        script = workflow_script("rock5b-image-build.yml", "Build stage '${{ env.STAGE }}'")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            script = script.replace("cd /build", f'cd "{base}"')
            script = script.replace("/tmp/build.log", str(base / "build.log"))
            stub = '''docker() {
    while [ "$1" != bash ]; do shift; done
    shift
    bash "$@"
}
make() {
    python3 -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "$@" >> "$CALLS"
    [ "$1" = 'HOST_TEMPIO_GO_ENV=GOPROXY=https://proxy.golang.org' ] || return 91
    if [ "$2" = host-tempio-source ]; then
        echo tempio-download
        return "$DOWNLOAD_RC"
    fi
    [ "$HAOS_DEFER_RAUC_SIGNING" = 1 ] || return 92
    echo main-build
    return "$BUILD_RC"
}
export -f make
'''
            calls = base / "calls.jsonl"
            result = run("bash", "-c", stub + script,
                         env=dict(os.environ, STAGE=stage, BUILD_TREE=tmp, CALLS=str(calls),
                                  DOWNLOAD_RC=str(download_rc), BUILD_RC=str(build_rc)))
            return result, calls.read_text(), (base / "build.log").read_text()

    def test_tempio_download_precedes_all_non_config_build_stages(self):
        targets = {
            "packages": "rockchip-mpp librga ffmpeg-rockchip hassio host-tempio os-agent",
            "kernel": "rockchip-mpp librga ffmpeg-rockchip hassio host-tempio os-agent linux rknpu mali-valhall",
            "full": "",
        }
        override = "HOST_TEMPIO_GO_ENV=GOPROXY=https://proxy.golang.org"
        for stage, selected in targets.items():
            with self.subTest(stage=stage):
                result, calls, log = self.run_tempio_build(stage)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual([json.loads(line) for line in calls.splitlines()],
                                 [[override, "host-tempio-source"], [override] + selected.split()])
                self.assertLess(log.index("tempio-download"), log.index("main-build"))
                self.assertIn("finished OK", result.stdout)

    def test_tempio_download_failure_stops_main_build_and_survives_tee(self):
        for stage in ("packages", "kernel", "full"):
            with self.subTest(stage=stage):
                result, calls, log = self.run_tempio_build(stage, download_rc=23)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(calls.splitlines()), 1)
                self.assertIn("tempio-download", log)
                self.assertNotIn("main-build", log)
                self.assertIn("rc=23", result.stdout)
                self.assertNotIn("finished OK", result.stdout)

    def test_tempio_preflight_does_not_mask_main_build_failure(self):
        result, calls, log = self.run_tempio_build("full", build_rc=24)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls.splitlines()), 2)
        self.assertIn("main-build", log)
        self.assertIn("rc=24", result.stdout)
        self.assertNotIn("finished OK", result.stdout)

    def test_tempio_proxy_does_not_affect_config_or_disable_checksums(self):
        workflow = (ROOT / ".github/workflows/rock5b-image-build.yml").read_text()
        self.assertIn("      - name: Build stage '${{ env.STAGE }}'\n"
                      "        if: env.STAGE != 'config'", workflow)
        config = workflow_script("rock5b-image-build.yml", "Generate build config (make rock5b_defconfig)")
        self.assertNotIn("HOST_TEMPIO_GO_ENV", config)
        script = workflow_script("rock5b-image-build.yml", "Build stage '${{ env.STAGE }}'")
        self.assertEqual(script.count("HOST_TEMPIO_GO_ENV='GOPROXY=https://proxy.golang.org'"), 2)
        for setting in ("GOSUMDB", "GONOSUMDB", "GOINSECURE", ",direct", "BR2_DL_HASH"):
            self.assertNotIn(setting, script)

    def test_real_tempio_rule_gate_matches_the_build_goal(self):
        workflow = (ROOT / ".github/workflows/rock5b-image-build.yml").read_text()
        gate_name = "Verify real Buildroot tempio source rules"
        self.assertIn(f"      - name: {gate_name}\n        if: env.STAGE != 'config'", workflow)
        gate = workflow_script("rock5b-image-build.yml", gate_name)
        self.assertIn("set -euo pipefail", gate)
        self.assertIn("python3 /checks/verify-rock5b-tempio.py /build /build/output host-tempio-source", gate)
        self.assertIn('${GITHUB_WORKSPACE}/.github/scripts:/checks:ro', gate)
        build = workflow_script("rock5b-image-build.yml", "Build stage '${{ env.STAGE }}'")
        self.assertIn("host-tempio-source &&", build)
        self.assertNotIn("host-tempio-download", gate + build)
        self.assertLess(workflow.index(f"      - name: {gate_name}"),
                        workflow.index("      - name: Build stage '${{ env.STAGE }}'"))
        self.assertIn("            /tmp/tempio-rules.log", workflow)

    def test_real_tempio_rule_gate_failure_survives_tee(self):
        script = workflow_script("rock5b-image-build.yml", "Verify real Buildroot tempio source rules")
        with tempfile.TemporaryDirectory() as tmp:
            script = script.replace("/tmp/tempio-rules.log", str(Path(tmp) / "rules.log"))
            result = run("bash", "-c", "docker() { return 7; }\n" + script,
                         env=dict(os.environ, BUILD_TREE=tmp, GITHUB_WORKSPACE=str(ROOT)))
            self.assertEqual(result.returncode, 7, result.stdout + result.stderr)

    def test_media_packages_cannot_be_dropped(self):
        script = workflow_script("rock5b-image-build.yml", "Audit the resolved Buildroot config")
        symbols = set(re.findall(r"\bBR2_[A-Za-z0-9_]+\b", script))
        symbols -= {"BR2_PACKAGE_LIBRKNNRT", "BR2_PACKAGE_FFMPEG", "BR2_PACKAGE_RTL8821CU"}
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / ".config"
            original = "".join(f"{symbol}=y\n" for symbol in sorted(symbols))
            original += 'BR2_LINUX_KERNEL_INTREE_DTS_NAME="rockchip/rk3588-rock-5b"\n'
            config.write_text(original)
            script = script.replace("/mnt/output", tmp)
            result = run("bash", "-c", script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for symbol in ("BR2_PACKAGE_ROCKCHIP_MPP", "BR2_PACKAGE_LIBRGA", "BR2_PACKAGE_FFMPEG_ROCKCHIP",
                           "BR2_PACKAGE_RAUC_JSON", "BR2_PACKAGE_UTIL_LINUX_BINARIES", "BR2_PACKAGE_PYTHON3"):
                with self.subTest(symbol=symbol):
                    config.write_text(original.replace(f"{symbol}=y\n", ""))
                    result = run("bash", "-c", script)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(symbol, result.stdout)
            for symbol in ("BR2_PACKAGE_FFMPEG", "BR2_PACKAGE_LIBRKNNRT"):
                with self.subTest(conflict=symbol):
                    config.write_text(original + f"{symbol}=y\n")
                    self.assertNotEqual(run("bash", "-c", script).returncode, 0)

    def test_target_selection_and_ova_gate(self):
        script = workflow_script("Builder.yml", "set-matrix")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "outputs"
            for targets, has_ova in (("rock5b", "false"), ("rock5b, ova", "true")):
                output.write_text("")
                env = dict(os.environ, TARGETS=targets, GITHUB_OUTPUT=str(output),
                           GITHUB_RUN_ID="12", GITHUB_RUN_ATTEMPT="1", GITHUB_SHA="abcdef123456")
                result = run("bash", "-c", script, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("has_ova=" + has_ova, output.read_text())
            for targets in ("no-such-board", "rock5b,", "rock5b;exit 0"):
                env["TARGETS"] = targets
                self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)
            workflow = (ROOT / ".github/workflows/Builder.yml").read_text()
            self.assertIn("needs.prepare.outputs.has_ova == 'true'", workflow)

    def test_analysis_rejects_unmatched_board_or_release(self):
        script = workflow_script("rootfs-analysis.yml", "Validate comparison inputs")
        for target, ref, expected in (("generic_x86_64", "18.5", 0),
                                      ("rock5b", "18.5", 1),
                                      ("generic_x86_64", "main", 1)):
            result = run("bash", "-c", script,
                         env=dict(os.environ, TARGET=target, UPSTREAM_REF=ref))
            self.assertEqual(result.returncode, expected, result.stderr)

    def test_rootfs_diff_detects_equal_size_content_changes(self):
        script = workflow_script("rootfs-analysis.yml", "Diff our rootfs against official release")
        code = script.split("python3 - <<'EOF' | tee analysis/report.txt\n", 1)[1].split("\nEOF", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "analysis").mkdir()
            for tree, content, manifest in (("off", "old", "official"), ("our", "new", "our")):
                (base / tree).mkdir()
                (base / tree / "same-size").write_text(content)
                (base / "analysis" / f"{manifest}_files.txt").write_text("3\t./same-size\n")
            code = code.replace("/tmp/off_tree", str(base / "off")).replace("/tmp/our_tree", str(base / "our"))
            result = run("python3", "-c", code, cwd=base)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("files with different content (1)", result.stdout)

    def test_rebuilds_have_distinct_versions(self):
        script = workflow_script("rock5b-image-build.yml", "Set image version and release tags")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            meta = base / "buildroot-external/meta"
            meta.parent.mkdir()
            versions = []
            tags = []
            for attempt in ("1", "2"):
                meta.write_text('VERSION_SUFFIX="dev"\n')
                output = base / "env"
                output.write_text("")
                env = dict(os.environ, BUILD_TREE=tmp, GITHUB_ENV=str(output),
                           GITHUB_OUTPUT=str(output), CHANNEL="dev",
                           GITHUB_RUN_ID="12", GITHUB_RUN_ATTEMPT=attempt, GITHUB_SHA="abcdef123456")
                result = run("bash", "-c", script, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertRegex(meta.read_text(), r'^VERSION_SUFFIX="dev[0-9]+"\n$')
                versions.append(meta.read_text())
                tags.append(output.read_text())
            self.assertNotEqual(*versions)
            self.assertEqual(*tags)
            self.assertRegex(tags[0], r'^history_prefix=v[0-9.]+-rock5b\.12\n$')


class MediaAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("media_audit", ROOT / ".github/scripts/audit-rock5b-media.py")
        cls.audit = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.audit)

    def test_rootfs_symlinks_and_escape_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lib").mkdir()
            (root / "lib/library.so").write_bytes(b"ELF")
            (root / "lib/absolute.so").symlink_to("/lib/library.so")
            self.assertEqual(self.audit.rooted_file(root, "lib/absolute.so"), root / "lib/library.so")
            (root / "lib/escape.so").symlink_to("../../outside")
            with self.assertRaisesRegex(ValueError, "escapes rootfs"):
                self.audit.rooted_file(root, "lib/escape.so")
            (root / "lib/loop.so").symlink_to("loop.so")
            with self.assertRaisesRegex(ValueError, "Symlink loop"):
                self.audit.rooted_file(root, "lib/loop.so")

    def test_components_are_all_mandatory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = "".join(f"#define CONFIG_{name} 1\n" for name in self.audit.COMPONENTS)
            (root / "config_components.h").write_text(config)
            (root / "config.h").write_text("".join(f"#define CONFIG_{name} 1\n" for name in ("RKMPP", "RKRGA", "LIBDRM")))
            self.audit.check_components(root)
            for name in self.audit.COMPONENTS:
                with self.subTest(component=name):
                    (root / "config_components.h").write_text(config.replace(f"CONFIG_{name} 1", f"CONFIG_{name} 0"))
                    with self.assertRaisesRegex(ValueError, name):
                        self.audit.check_components(root)

    def test_readelf_version_needs_and_definitions_are_distinct(self):
        output = {
            "--file-header": "Class: ELF64\nMachine: AArch64\nType: DYN (Shared object file)\n",
            "--dynamic": "(NEEDED) Shared library: [libc.so.6]\n(SONAME) Library soname: [librga.so]\n",
            "--version-info": "Version definition section '.gnu.version_d':\n  Name: RGA_1\nVersion needs section '.gnu.version_r':\n  File: libc.so.6 Cnt: 1\n  Name: GLIBC_2.29 Flags: none Version: 2\n",
            "--program-headers": "",
        }
        with mock.patch.object(self.audit, "readelf", side_effect=lambda path, option: output[option]):
            info = self.audit.elf_info(Path("librga.so"))
            self.assertEqual(info["definitions"], {"RGA_1"})
            self.assertEqual(info["requirements"], {"libc.so.6": {"GLIBC_2.29"}})
            self.assertEqual(info["soname"], "librga.so")
            output["--dynamic"] += "(RUNPATH) Library runpath: [/home/build/lib]\n"
            with self.assertRaisesRegex(ValueError, "search path"):
                self.audit.elf_info(Path("librga.so"))
            output["--file-header"] = "Class: ELF64\nMachine: AArch64\nType: REL (Relocatable file)\n"
            with self.assertRaisesRegex(ValueError, "linked executable"):
                self.audit.elf_info(Path("librga.so"))
            output["--file-header"] = "Class: ELF64\nMachine: Advanced Micro Devices X86-64\n"
            with self.assertRaisesRegex(ValueError, "AArch64"):
                self.audit.elf_info(Path("librga.so"))

    def test_actual_dependency_provider_must_supply_required_abi(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "usr/lib").mkdir(parents=True)
            (root / "usr/lib/librga.so").write_bytes(b"ELF")
            (root / "usr/lib/libc.so.6").write_bytes(b"ELF")
            infos = {
                "librga.so": {"needed": ["libc.so.6"], "soname": "librga.so", "definitions": set(),
                              "requirements": {"libc.so.6": {"GLIBC_2.29"}}, "interpreter": None},
                "libc.so.6": {"needed": [], "soname": "libc.so.6", "definitions": {"GLIBC_2.29"},
                              "requirements": {}, "interpreter": None},
            }
            with mock.patch.object(self.audit, "elf_info", side_effect=lambda path: infos[path.name]):
                result = self.audit.audit_elf_tree(root, ["usr/lib/librga.so"])
                self.assertEqual(len(result), 2)
                infos["librga.so"]["needed"] = []
                with self.assertRaisesRegex(ValueError, "not in its DT_NEEDED"):
                    self.audit.audit_elf_tree(root, ["usr/lib/librga.so", "usr/lib/libc.so.6"])
                infos["librga.so"]["needed"] = ["libc.so.6"]
                infos["libc.so.6"]["definitions"] = {"GLIBC_2.17"}
                with self.assertRaisesRegex(ValueError, "lacks GLIBC_2.29"):
                    self.audit.audit_elf_tree(root, ["usr/lib/librga.so"])
                (root / "usr/lib/libc.so.6").unlink()
                with self.assertRaisesRegex(ValueError, "Unresolved target dependency"):
                    self.audit.audit_elf_tree(root, ["usr/lib/librga.so"])

    def test_complete_media_audit_and_mixed_header_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / ".github/scripts/audit-rock5b-media.py"
            script.parent.mkdir(parents=True)
            script.touch()
            output = root / "output"
            for name in ("ffmpeg-rockchip", "rockchip-mpp", "librga"):
                package = root / "buildroot-external/package" / name
                package.mkdir(parents=True)
                (package / f"{name}.mk").write_text(f"{name.upper().replace('-', '_')}_VERSION = test\n")
                build = output / "build" / f"{name}-test"
                build.mkdir(parents=True)
                if name != "librga":
                    patches = root / "buildroot-external/board/radxa/rock5b/patches" / name
                    patches.mkdir(parents=True)
                    (patches / "0001-test.patch").write_text(
                        "diff --git a/fix.c b/fix.c\n--- a/fix.c\n+++ b/fix.c\n"
                        "@@ -1 +1 @@\n-old\n+fixed\n")
                    (build / "fix.c").write_text("fixed\n")
            ffmpeg = output / "build/ffmpeg-rockchip-test"
            (ffmpeg / "config_components.h").write_text("".join(f"#define CONFIG_{name} 1\n" for name in self.audit.COMPONENTS))
            (ffmpeg / "config.h").write_text("".join(f"#define CONFIG_{name} 1\n" for name in ("RKMPP", "RKRGA", "LIBDRM")))
            (ffmpeg / "RELEASE").write_text("8.1.3\n")
            rga = output / "build/librga-test"
            (rga / "include").mkdir()
            (rga / "include/im2d.h").write_text("pinned header")
            (rga / "libs/Linux/gcc-aarch64").mkdir(parents=True)
            (rga / "libs/Linux/gcc-aarch64/librga.so").write_bytes(b"ELF")
            for tree, files in (
                ("target", ["usr/bin/ffmpeg", "usr/bin/ffprobe", "usr/lib/librockchip_mpp.so", "usr/lib/librga.so", "usr/lib/libavcodec.so", "usr/lib/libavfilter.so"]),
                ("host/aarch64-buildroot-linux-gnu/sysroot", ["usr/lib/librockchip_mpp.so", "usr/lib/librga.so", "usr/lib/libavcodec.so", "usr/lib/libavfilter.so"]),
            ):
                for name in files:
                    path = output / tree / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"ELF")
            headers = output / "host/aarch64-buildroot-linux-gnu/sysroot/usr/include/rockchip"
            headers.mkdir(parents=True)
            for name in ("rk_mpi.h", "mpp_buffer.h", "mpp_frame.h", "rk_venc_cfg.h"):
                (headers / name).write_text("header")
            headers = output / "host/aarch64-buildroot-linux-gnu/sysroot/usr/include/rga"
            headers.mkdir()
            (headers / "im2d.h").write_text("pinned header")
            pc = output / "host/aarch64-buildroot-linux-gnu/sysroot/usr/lib/pkgconfig"
            pc.mkdir()
            (pc / "rockchip_mpp.pc").write_text("Version: 1.3.10\n")
            (pc / "librga.pc").write_text("Version: 1.10.6\n")
            info = {"needed": [], "soname": None, "definitions": set(), "requirements": {}, "interpreter": None}
            sonames = {"librockchip_mpp.so": "librockchip_mpp.so.1", "librga.so": "librga.so",
                       "libavcodec.so": "libavcodec.so.62", "libavfilter.so": "libavfilter.so.11"}
            dependencies = {"ffmpeg": ["libavcodec.so.62", "libavfilter.so.11"],
                            "ffprobe": ["libavcodec.so.62"],
                            "librockchip_mpp.so": ["libc.so.6"],
                            "librga.so": ["libc.so.6", "libstdc++.so.6"],
                            "libavcodec.so": ["librockchip_mpp.so.1"], "libavfilter.so": ["librga.so"]}
            for tree in (output / "target", output / "host/aarch64-buildroot-linux-gnu/sysroot"):
                for name, soname in sonames.items():
                    if name != soname:
                        (tree / "usr/lib" / soname).symlink_to(name)
            for name in ("libc.so.6", "libstdc++.so.6"):
                (output / "target/usr/lib" / name).write_bytes(b"ELF")
            metadata = {name: dict(info, soname=sonames.get(name), needed=dependencies.get(name, []))
                        for name in (*dependencies, "libc.so.6", "libstdc++.so.6")}
            with mock.patch.object(self.audit, "__file__", str(script)), \
                    mock.patch.object(self.audit, "elf_info", side_effect=lambda path: metadata[path.name]), \
                    mock.patch.object(self.audit, "readelf", side_effect=lambda path, option: path.read_bytes().hex()):
                result = self.audit.audit(output)
                self.assertEqual(result["ffmpeg_release"], "8.1.3")
                self.assertEqual(result["source_revisions"]["librga"], "test")
                self.assertIn("not performed", result["hardware_validation"])
                self.assertEqual(result["source_patches"], {
                    "ffmpeg-rockchip": ["0001-test.patch"], "rockchip-mpp": ["0001-test.patch"],
                })
                for name in ("ffmpeg-rockchip", "rockchip-mpp"):
                    source = output / "build" / f"{name}-test" / "fix.c"
                    with self.subTest(unpatched_source=name):
                        source.write_text("old\n")
                        with self.assertRaisesRegex(ValueError, f"Source patch not present in {name}"):
                            self.audit.audit(output)
                        source.write_text("fixed\n")
                (output / "staging").symlink_to("/build/output/host/aarch64-buildroot-linux-gnu/sysroot")
                self.assertEqual(self.audit.audit(output)["source_revisions"], result["source_revisions"])
                for name in sonames:
                    with self.subTest(missing_soname=name):
                        original = metadata[name]["soname"]
                        metadata[name]["soname"] = None
                        with self.assertRaisesRegex(ValueError, "SONAME"):
                            self.audit.audit(output)
                        metadata[name]["soname"] = original
                    with self.subTest(missing_dependency=name):
                        original = metadata[name]["needed"]
                        metadata[name]["needed"] = []
                        with self.assertRaisesRegex(ValueError, "media dependency|media library"):
                            self.audit.audit(output)
                        metadata[name]["needed"] = original
                target_rga = output / "target/usr/lib/librga.so"
                target_rga.write_bytes(b"wrong target code")
                with self.assertRaisesRegex(ValueError, "RGA target .text differs"):
                    self.audit.audit(output)
                with mock.patch.object(self.audit, "readelf", return_value="pinned section data"):
                    self.audit.audit(output)
                target_rga.write_bytes(b"ELF")
                (headers / "im2d.h").write_text("wrong version")
                with self.assertRaisesRegex(ValueError, "header differs"):
                    self.audit.audit(output)

    def test_jpeg_kernel_configuration_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            self.assertIn("packages-only", self.audit.check_kernel_config(output))
            headers = output / "build/linux-headers-6.18.68/.config"
            headers.parent.mkdir(parents=True)
            headers.write_text("CONFIG_ROCKCHIP_MPP_SERVICE=y\n")
            self.assertIn("packages-only", self.audit.check_kernel_config(output))
            config = output / "build/linux-6.18.68/.config"
            config.parent.mkdir()
            required = ("CONFIG_ROCKCHIP_MPP_SERVICE", "CONFIG_ROCKCHIP_MPP_VEPU2_JPEG")
            contents = "".join(f"{symbol}=y\n" for symbol in required)
            config.write_text(contents)
            self.assertIn("VEPU2 JPEG enabled", self.audit.check_kernel_config(output))
            for symbol in required:
                for value in ("m", "n"):
                    with self.subTest(symbol=symbol, value=value):
                        config.write_text(contents.replace(f"{symbol}=y", f"{symbol}={value}"))
                        with self.assertRaisesRegex(ValueError, symbol):
                            self.audit.check_kernel_config(output)
            second = output / "build/linux-old/.config"
            second.parent.mkdir()
            second.write_text(contents)
            with self.assertRaisesRegex(ValueError, "kernel configuration, got 2"):
                self.audit.check_kernel_config(output)

    def test_source_patch_gate_inside_parent_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run("git", "init", "-q", str(root))
            self.assertEqual(result.returncode, 0, result.stderr)
            script = root / ".github/scripts/audit-rock5b-media.py"
            builds = {}
            for name in ("ffmpeg-rockchip", "rockchip-mpp"):
                patches = root / "buildroot-external/board/radxa/rock5b/patches" / name
                patches.mkdir(parents=True)
                (patches / "0001-test.patch").write_text(
                    "diff --git a/fix.c b/fix.c\n--- a/fix.c\n+++ b/fix.c\n"
                    "@@ -1 +1 @@\n-old\n+fixed\n")
                builds[name] = root / "output/build" / name
                builds[name].mkdir(parents=True)
                (builds[name] / "fix.c").write_text("fixed\n")
            with mock.patch.object(self.audit, "__file__", str(script)):
                self.assertEqual(set(self.audit.check_source_patches(builds)), set(builds))
                for name, build in builds.items():
                    with self.subTest(package=name):
                        source = build / "fix.c"
                        source.write_text("old\n")
                        with self.assertRaisesRegex(ValueError, f"Source patch not present in {name}"):
                            self.audit.check_source_patches(builds)
                        self.assertEqual(source.read_text(), "old\n")
                        source.write_text("fixed\n")

    def test_source_patch_gate_rejects_missing_second_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run("git", "init", "-q", str(root))
            self.assertEqual(result.returncode, 0, result.stderr)
            script = root / ".github/scripts/audit-rock5b-media.py"
            builds = {}
            for name in ("ffmpeg-rockchip", "rockchip-mpp"):
                patches = root / "buildroot-external/board/radxa/rock5b/patches" / name
                patches.mkdir(parents=True)
                builds[name] = root / "output/build" / name
                builds[name].mkdir(parents=True)
                for number, filename in ((1, "existing.c"), (2, "decoder.c")):
                    (patches / f"{number:04d}-test.patch").write_text(
                        f"diff --git a/{filename} b/{filename}\n"
                        f"--- a/{filename}\n+++ b/{filename}\n"
                        "@@ -1 +1 @@\n-old\n+fixed\n")
                    (builds[name] / filename).write_text("fixed\n")
            with mock.patch.object(self.audit, "__file__", str(script)):
                applied = self.audit.check_source_patches(builds)
                for name, build in builds.items():
                    self.assertEqual(applied[name], ["0001-test.patch", "0002-test.patch"])
                    with self.subTest(package=name):
                        decoder = build / "decoder.c"
                        decoder.write_text("old\n")
                        with self.assertRaisesRegex(ValueError, "0002-test.patch"):
                            self.audit.check_source_patches(builds)
                        decoder.write_text("fixed\n")

    def test_missing_board_source_patches_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / ".github/scripts/audit-rock5b-media.py"
            with mock.patch.object(self.audit, "__file__", str(script)):
                with self.assertRaisesRegex(ValueError, "Missing Rock 5B source patches: ffmpeg-rockchip"):
                    self.audit.check_source_patches({})

    def test_sysroot_selection_rejects_missing_or_ambiguous_toolchains(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "sysroot, got 0"):
                self.audit.staging_root(root)
            (root / "host/aarch64-buildroot-linux-gnu/sysroot").mkdir(parents=True)
            self.assertEqual(self.audit.staging_root(root), root / "host/aarch64-buildroot-linux-gnu/sysroot")
            (root / "host/other-target/sysroot").mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "sysroot, got 2"):
                self.audit.staging_root(root)

    def test_empty_artifact_and_stale_build_directories_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "empty").touch()
            with self.assertRaisesRegex(ValueError, "empty artifact"):
                self.audit.rooted_file(root, "empty")
            (root / "build/ffmpeg-rockchip-old").mkdir(parents=True)
            (root / "build/ffmpeg-rockchip-new").mkdir()
            with self.assertRaisesRegex(ValueError, "got 2"):
                self.audit.one_build(root, "ffmpeg-rockchip")


class KernelBoundsTests(unittest.TestCase):
    def test_patch_application_and_compiled_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for patch in sorted(PATCHES.glob("rk3588-fwport-*.patch")):
                result = run("git", "apply", "--include=drivers/video/rockchip/*",
                             str(patch), cwd=work)
                self.assertEqual(result.returncode, 0, f"{patch.name}: {result.stderr}")
            source = work / "drivers/video/rockchip/mpp"
            common = (source / "mpp_common.c").read_text()
            encoder = (source / "mpp_rkvenc2.c").read_text()
            decoder = (source / "mpp_rkvdec2.c").read_text()
            def function(text, name):
                match = re.search(rf"^(?:static )?int {name}\([\s\S]*?^\}}", text, re.M)
                self.assertIsNotNone(match)
                return match[0]
            functions = "\n".join((function(common, "mpp_check_req"),
                                     function(common, "mpp_extract_reg_offset_info"),
                                     function(encoder, "rkvenc_extract_task_msg")))
            self.assertIn("mpp_extract_reg_offset_info(&task->off_inf, req);", decoder)
            harness = Path(__file__).with_name("mpp_bounds_harness.c").read_text()
            test_c = work / "bounds.c"
            test_c.write_text(harness.replace("/* DRIVER_FUNCTIONS */", functions))
            result = run("cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                         "-Wno-unused-parameter", "-Wno-sign-compare",
                         "-fsanitize=undefined,bounds",
                         "-fno-sanitize-recover=all", str(test_c), "-o", str(work / "bounds"))
            self.assertEqual(result.returncode, 0, result.stderr)
            result = run(str(work / "bounds"))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TempioRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("tempio_rules", ROOT / ".github/scripts/verify-rock5b-tempio.py")
        cls.verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.verifier)

    def database(self):
        stamp = "/build/output/build/host-tempio-2026.07.0/.stamp_downloaded"
        return (f"HOST_TEMPIO_TARGET_SOURCE={stamp}\n"
                "HOST_TEMPIO_FINAL_DOWNLOAD_DEPENDENCIES=host-go\n"
                "HOST_TEMPIO_DL_ENV=GOFLAGS=-mod=vendor GOPROXY=off GOPROXY=direct "
                "GOPROXY=https://proxy.golang.org\n"
                f"host-tempio-source: {stamp}\n"
                f"{stamp}: | prepare dependencies host-go\n")

    def test_generated_source_rule_and_effective_proxy(self):
        self.assertEqual(self.verifier.verify_database(self.database(), "host-tempio-source"),
                         "/build/output/build/host-tempio-2026.07.0/.stamp_downloaded")

    def test_nonexistent_download_goal_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "No real Buildroot source rule"):
            self.verifier.verify_database(self.database(), "host-tempio-download")

    def test_source_stamp_and_download_dependency_are_mandatory(self):
        for old, new in ((".stamp_downloaded", ".stamp_built"),
                         (" | prepare dependencies host-go", " | prepare dependencies"),
                         ("HOST_TEMPIO_FINAL_DOWNLOAD_DEPENDENCIES=host-go", "HOST_TEMPIO_FINAL_DOWNLOAD_DEPENDENCIES="),
                         ("HOST_TEMPIO_TARGET_SOURCE=", "OTHER_TARGET_SOURCE=")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.verifier.verify_database(self.database().replace(old, new), "host-tempio-source")

    def test_proxy_after_package_override_cannot_fall_back_to_direct(self):
        for suffix in (" GOPROXY=direct", ",direct"):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, "Effective tempio download GOPROXY"):
                self.verifier.verify_database(
                    self.database().replace("GOPROXY=https://proxy.golang.org\n",
                                            "GOPROXY=https://proxy.golang.org" + suffix + "\n"),
                    "host-tempio-source")

    def test_query_uses_actual_buildroot_database_without_building(self):
        result = subprocess.CompletedProcess([], 0, self.database(), "")
        with mock.patch.object(self.verifier.subprocess, "run", return_value=result) as query, \
                mock.patch("builtins.print"):
            self.verifier.verify(Path("/tree"), Path("/output"), "host-tempio-source")
        command = query.call_args.args[0]
        self.assertIn("--print-data-base", command)
        self.assertIn("printvars", command)
        self.assertEqual(command[command.index("-C") + 1], "/tree/buildroot")
        self.assertIn("O=/output", command)
        self.assertIn("BR2_EXTERNAL=/tree/buildroot-external", command)
        self.assertIn("HOST_TEMPIO_GO_ENV=GOPROXY=https://proxy.golang.org", command)
        self.assertNotIn("host-tempio", command)
        self.assertNotIn("host-tempio-source", command)


if __name__ == "__main__":
    unittest.main()
