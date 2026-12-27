"""Execute pinned decoder/public wrappers with mocked MPP, not hardware validation."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PATCH_DIR = ROOT / "buildroot-external/board/radxa/rock5b/patches/ffmpeg-rockchip"
PATCH = PATCH_DIR / "0002-rkmppdec-fix-drain-and-eos-lifetime.patch"
HARNESS = Path(__file__).with_name("rkmppdec_lifetime_harness.c")
BASE = "3214b34b1ab3deebe0ffe071b8441943c2474798"
SHA = "f604c630c28daf71a6b1b772905e4ab7203fc701a4251f9d912b2a8b1640fa86"
CACHE = Path("/tmp/haos-media-packages-3214b34b") / ("ffmpeg-rockchip-" + BASE)
FILES = ("libavcodec/rkmppdec.c", "libavcodec/rkmppdec.h")
FUNCTIONS = (
    "rkmpp_decode_close", "rkmpp_mjpeg_get_frame", "rkmpp_get_frame",
    "rkmpp_send_eos", "rkmpp_mjpeg_put_packet", "rkmpp_send_packet",
    "rkmpp_decode_receive_frame", "rkmpp_decode_flush",
)
WRAPPERS = (
    "decode_ctx", "decode_get_packet", "ff_decode_get_packet", "guess_correct_pts",
    "fill_frame_props", "ff_decode_receive_frame_internal", "decode_receive_frame_internal",
    "avcodec_send_packet", "apply_cropping", "frame_validate", "ff_decode_receive_frame",
    "ff_decode_flush_buffers",
)
PUBLIC = ("avcodec_receive_frame_flags", "avcodec_receive_frame", "avcodec_flush_buffers")


def checked(*args, **kwargs):
    result = subprocess.run(args, text=True, capture_output=True, timeout=60, **kwargs)
    if result.returncode:
        raise AssertionError(f"{args}:\n{result.stdout}{result.stderr}")
    return result


def function(text, name):
    match = re.search(rf"^(?:static |int |av_cold |void )[^\n]*\b{re.escape(name)}\([\s\S]*?^\}}", text, re.M)
    if not match or "uncovered preimage" in match[0]:
        raise AssertionError(f"missing complete function: {name}")
    return match[0]


def structure(text, name):
    match = re.search(rf"^typedef struct {name} \{{[\s\S]*?^\}} {name};", text, re.M)
    if not match or "uncovered preimage" in match[0]:
        raise AssertionError(f"missing complete structure: {name}")
    return match[0]


def preimages(text):
    images = {}
    for block in re.split(r"(?=^diff --git )", text, flags=re.M):
        target = re.match(r"diff --git a/(\S+) b/(\S+)\n", block)
        if not target:
            continue
        if target[1] != target[2] or target[1] not in FILES:
            raise AssertionError("unexpected patch target")
        lines = []
        for hunk in re.split(r"(?=^@@ )", block, flags=re.M)[1:]:
            header, *body = hunk.splitlines(keepends=True)
            start, count = map(int, re.match(r"@@ -(\d+),(\d+) \+", header).groups())
            while len(lines) < start - 1:
                lines.append("/* uncovered preimage: never compiled */\n")
            old = [line[1:] for line in body if line.startswith((" ", "-"))]
            if len(old) != count or len(lines) != start - 1:
                raise AssertionError("invalid/overlapping hunk")
            lines.extend(old)
        images[target[1]] = "".join(lines)
    if set(images) != set(FILES):
        raise AssertionError("decoder patch must change exactly rkmppdec.c/.h")
    return images


class Rock5bFfmpegDecodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="rock5b-ffmpeg-decode-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.text = PATCH.read_text()
        cls.offline = preimages(cls.text)
        cls.harness = HARNESS.read_text()
        cls.snapshots = cls.harness.split("/* BEGIN PINNED WRAPPERS */\n", 1)[1].split(
            "\n/* END PINNED WRAPPERS */", 1)[0]
        cls.source = Path(os.environ.get("ROCK5B_FFMPEG_SOURCE", str(CACHE)))
        cls.full = all((cls.source / f).is_file() for f in (*FILES, "libavcodec/decode.c", "libavcodec/avcodec.c"))
        if "ROCK5B_FFMPEG_SOURCE" in os.environ and not cls.full:
            raise AssertionError("explicit ROCK5B_FFMPEG_SOURCE lacks the fixed decoder source")
        cls.baseline = {f: (cls.source / f).read_text() for f in FILES} if cls.full else cls.offline
        cls.results = {}
        # Always execute the offline route, even when a complete cache exists.
        for mode, images in (("offline", cls.offline), ("source", cls.baseline)):
            for engine in ("git", "patch"):
                work = cls.work / (mode + "-" + engine)
                for f, text in images.items():
                    p = work / f
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(text)
                if engine == "git":
                    checked("git", "apply", "--check", "--whitespace=error-all", str(PATCH), cwd=work)
                    checked("git", "apply", "--whitespace=error-all", str(PATCH), cwd=work)
                else:
                    for dry in (True, False):
                        args = ("--dry-run",) if dry else ()
                        result = checked("patch", "--batch", "--forward", *args,
                                         "-p1", "-F0", "-i", str(PATCH), cwd=work)
                        if re.search(r"fuzz|offset|reject|failed", result.stdout + result.stderr, re.I):
                            raise AssertionError(result.stdout + result.stderr)
                cls.results[mode, engine] = {f: (work / f).read_text() for f in FILES}

    def test_fixed_source_complete_context_and_application(self):
        self.assertIn(BASE, self.text)
        self.assertIn(SHA, self.text)
        self.assertIn("6cf02ab253b6db79d1076f796489402571d69cd3", self.text)
        for mode in ("offline", "source"):
            self.assertEqual(self.results[mode, "git"], self.results[mode, "patch"])
        self.assertFalse(list(self.work.rglob("*.rej")))
        for name in FUNCTIONS:
            self.assertEqual(function(self.results["offline", "git"][FILES[0]], name),
                             function(self.results["source", "git"][FILES[0]], name))
            function(self.offline[FILES[0]], name)
        self.assertEqual(structure(self.results["offline", "git"][FILES[1]], "RKMPPDecContext"),
                         structure(self.results["source", "git"][FILES[1]], "RKMPPDecContext"))
        for name in (*WRAPPERS, *PUBLIC):
            function(self.snapshots, name)
        if self.full:
            decode = (self.source / "libavcodec/decode.c").read_text()
            avcodec = (self.source / "libavcodec/avcodec.c").read_text()
            for name in WRAPPERS:
                self.assertEqual(function(self.snapshots, name), function(decode, name))
            for name in PUBLIC:
                self.assertEqual(function(self.snapshots, name), function(avcodec, name))
            self.assertEqual(structure(self.harness, "DecodeContext"), structure(decode, "DecodeContext"))
            for f, sparse in self.offline.items():
                # Every represented preimage line must match the immutable full source.
                full = (self.source / f).read_text().splitlines()
                for i, line in enumerate(sparse.splitlines()):
                    if "uncovered preimage" not in line:
                        self.assertEqual(line, full[i], (f, i + 1))
            archive = self.source.with_suffix(".tar.gz")
            if archive.is_file():
                self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), SHA)
                with tarfile.open(archive) as tar:
                    for f in (*FILES, "libavcodec/decode.c", "libavcodec/avcodec.c"):
                        self.assertEqual(tar.extractfile(self.source.name + "/" + f).read(),
                                         (self.source / f).read_bytes())

    def test_sequential_encoder_then_decoder_on_complete_source(self):
        # Offline uses the existing encoder preimage helper, with no cache skips.
        import test_rock5b_ffmpeg as encoder
        encoder_images = encoder.preimages(encoder.PATCH.read_text())
        for engine in ("git", "patch"):
            work = self.work / ("series-" + engine)
            for f, text in {**encoder_images, **self.offline}.items():
                p = work / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
            if self.full:
                # Copy the REAL complete original tree, never patch the cache.
                shutil.copytree(self.source, work, dirs_exist_ok=True)
            for patch in (encoder.PATCH, PATCH):
                if engine == "git":
                    checked("git", "apply", "--check", "--whitespace=error-all", str(patch), cwd=work)
                    checked("git", "apply", "--whitespace=error-all", str(patch), cwd=work)
                else:
                    result = checked("patch", "--batch", "--forward", "-p1", "-F0", "-i", str(patch), cwd=work)
                    self.assertNotRegex(result.stdout + result.stderr, r"(?i)fuzz|offset|reject|failed")
            for f in FILES:
                for name in FUNCTIONS if f.endswith(".c") else ():
                    self.assertEqual(function((work / f).read_text(), name),
                                     function(self.results["offline", "git"][f], name))

    def test_actual_decoder_and_public_wrappers_sanitized_positive_and_negative(self):
        compiler = shutil.which("cc")
        self.assertIsNotNone(compiler, "core decoder regression requires host cc; do not skip")
        source = self.results["offline", "git"][FILES[0]]
        header = self.results["offline", "git"][FILES[1]]
        functions = "\n\n".join(function(source, n) for n in FUNCTIONS)
        harness = self.harness.replace("#define INSERT_STRUCTURES", structure(header, "RKMPPDecContext"))
        harness = harness.replace("#define INSERT_FUNCTIONS", functions)
        generated = self.work / "lifetime.c"
        exe = self.work / "lifetime"
        env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
                   UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1")

        def compile_run(text, scenario=None, negative=False):
            generated.write_text(text)
            checked(compiler, "-std=c11", "-O1", "-g", "-Wall", "-Wextra",
                    "-Werror=implicit-function-declaration", "-fno-omit-frame-pointer",
                    "-fno-pie", "-no-pie", "-fsanitize=address,undefined",
                    str(generated), "-o", str(exe))
            args = [str(exe)] + ([scenario] if scenario else [])
            result = subprocess.run(args, text=True, capture_output=True, timeout=10, env=env)
            if negative:
                self.assertNotEqual(result.returncode, 0, scenario)
            else:
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stderr, "")
            return result

        result = compile_run(harness)
        self.assertIn("decoder actual-function public-wrapper regressions passed", result.stdout)
        # Exact original complete functions, not a toy approximation of each bug.
        original = harness
        for name in FUNCTIONS:
            original = original.replace(function(source, name), function(self.offline[FILES[0]], name))
        for scenario, evidence in (("eos-data", "empty blocking drain after last EOS frame"),
                                   ("discard", "x.f.pts==4"),
                                   ("eos-full", "unbounded EOS put-only retry"),
                                   ("pending", "x.r.last_pts==AV_NOPTS_VALUE")):
            with self.subTest(original_negative=scenario):
                broken = compile_run(original, scenario, negative=True)
                self.assertIn(evidence, broken.stdout + broken.stderr)
        # Reject the tempting public-contract violation: returning EAGAIN on drain timeout.
        guard = "return AVERROR_EXTERNAL;\n        }\n    }\n}"
        callback = function(source, "rkmpp_decode_receive_frame")
        self.assertEqual(callback.count(guard), 1)
        broken = compile_run(harness.replace(callback, callback.replace(guard, "return AVERROR(EAGAIN);\n        }\n    }\n}")),
                             "eos-full", negative=True)
        self.assertIn("==AVERROR_EXTERNAL", broken.stderr)
        # Missing close unref must be detected as a real leak under ASan, not only text.
        close = function(source, "rkmpp_decode_close")
        broken_close = close.replace("    av_packet_unref(&r->last_pkt);\n", "")
        self.assertNotEqual(close, broken_close)
        broken = compile_run(harness.replace(close, broken_close), "close-leak", negative=True)
        self.assertIn("LeakSanitizer: detected memory leaks", broken.stderr)
        # A different stream length on every reset must start synthetic PTS anew.
        flush = function(source, "rkmpp_decode_flush")
        broken_flush = flush.replace("    r->last_pts = AV_NOPTS_VALUE;\n", "")
        self.assertNotEqual(flush, broken_flush)
        broken = compile_run(harness.replace(flush, broken_flush), "loops", negative=True)
        self.assertIn("x.r.last_pts==AV_NOPTS_VALUE", broken.stderr)


if __name__ == "__main__":
    unittest.main()
