"""Pinned RKMPP + real encode.c legacy/public wrappers under ASan/UBSan.

FFmpeg 3214b34b (LGPL 2.1+) and MPP 9b56348c contracts are documented in the
patch/harness. Complete encode.c functions are embedded verbatim in the C
harness for offline CI and compared with ROCK5B_FFMPEG_SOURCE/the fixed cache.
The MPP mock models trylock rejection, timed output and ownership, not hardware
or worker scheduling. No installation, network or third-party source changes.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / "buildroot-external/board/radxa/rock5b/patches/ffmpeg-rockchip/0001-rkmppenc-fix-async-frame-and-eos-lifetime.patch"
HARNESS = Path(__file__).with_name("rkmppenc_lifetime_harness.c")
BASE = "3214b34b1ab3deebe0ffe071b8441943c2474798"
MPP_BASE = "9b56348cc61393c84662e6d6dd78feae67773a36"
CACHE = Path("/tmp/haos-media-packages-3214b34b") / ("ffmpeg-rockchip-" + BASE)
FILES = ("libavcodec/rkmppenc.c", "libavcodec/rkmppenc.h")
FUNCTIONS = (
    "get_sent_frame_count", "get_oldest_unsent_frame", "release_frame",
    "rkmpp_release_packet_frame", "clear_frame_list", "get_free_frame",
    "rkmpp_submit_frame", "rkmpp_send_frame", "rkmpp_get_packet",
    "rkmpp_encode_frame", "rkmpp_encode_close",
)

WRAPPERS = (
    "encode_ctx", "encode_make_refcounted", "ff_encode_get_frame",
    "ff_encode_encode_cb", "encode_simple_internal", "encode_simple_receive_packet",
    "encode_receive_packet_internal", "encode_send_frame_internal",
    "avcodec_send_frame", "avcodec_receive_packet",
)
# Exact pre-review callback: both reported P1s must fail through the REAL public
# wrappers, not a manually retrying callback driver or a source-only assertion.
UNBOUNDED_CALLBACK = '''static int rkmpp_encode_frame(AVCodecContext *avctx, AVPacket *packet,
                              const AVFrame *frame, int *got_packet)
{
    RKMPPEncContext *r = avctx->priv_data;
    MPPEncFrame *mpp_enc_frame = NULL;
    int ret;
    int timeout = (avctx->codec_id == AV_CODEC_ID_H264 ||
                   avctx->codec_id == AV_CODEC_ID_HEVC ||
                   avctx->codec_id == AV_CODEC_ID_MJPEG) &&
                   !(avctx->flags & AV_CODEC_FLAG_LOW_DELAY)
                   ? MPP_TIMEOUT_NON_BLOCK : MPP_TIMEOUT_BLOCK;

    *got_packet = 0;
    if (r->eos_received)
        return frame ? AVERROR_EOF : 0;
    if (frame && r->eos_queued)
        return AVERROR_EOF;

    /* Legacy encode consumes each input even when older output must drain first. */
    if (frame || !r->eos_queued) {
        mpp_enc_frame = rkmpp_submit_frame(avctx, (AVFrame *)frame);
        if (!mpp_enc_frame) {
            av_log(avctx, AV_LOG_ERROR, "Failed to submit frame on input\\n");
            return AVERROR(ENOMEM);
        }
        if (!frame)
            r->eos_queued = 1;
    }

    while ((mpp_enc_frame = get_oldest_unsent_frame(r->frame_list)) &&
           get_sent_frame_count(r->frame_list) < r->async_frames) {
        ret = rkmpp_send_frame(avctx, mpp_enc_frame);
        if (ret == AVERROR(EAGAIN))
            break; /* get output to relieve backpressure, never spin on put */
        if (ret)
            return ret;
    }

    if (!frame) {
        /* NULL with no packet ends legacy drain, so never return EAGAIN here. */
        timeout = get_sent_frame_count(r->frame_list) ? MPP_TIMEOUT_BLOCK : 1000;
    }
    ret = rkmpp_get_packet(avctx, packet, timeout);
    if (ret == AVERROR(EAGAIN))
        return frame ? 0 : AVERROR_EXTERNAL;
    if (ret == AVERROR_EOF)
        return 0;
    if (ret)
        return ret;
    *got_packet = 1;

    return 0;
}'''


def checked(*args, **kwargs):
    result = subprocess.run(args, text=True, capture_output=True, timeout=60, **kwargs)
    if result.returncode:
        raise AssertionError(f"{args}:\n{result.stdout}{result.stderr}")
    return result


def preimages(text):
    """Reconstruct covered baseline lines; inert gaps are never compiled."""
    images = {}
    blocks = re.split(r"(?=^diff --git )", text, flags=re.M)
    for block in blocks:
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
                lines.append("/* not needed by the lifetime regression */\n")
            old = [line[1:] for line in body if line.startswith((" ", "-"))]
            if len(old) != count:
                raise AssertionError("invalid old hunk count")
            if len(lines) != start - 1:
                raise AssertionError("overlapping hunks")
            lines.extend(old)
        images[target[1]] = "".join(lines)
    if set(images) != set(FILES):
        raise AssertionError("patch must change exactly rkmppenc.c and .h")
    return images


def function(text, name):
    match = re.search(rf"^(?:static |int )[^\n]*\b{re.escape(name)}\([\s\S]*?^\}}", text, re.M)
    if not match:
        raise AssertionError(f"missing complete postimage function: {name}")
    if "not needed by the lifetime regression" in match[0]:
        raise AssertionError(f"incomplete patch context for {name}")
    return match[0]


class Rock5bFfmpegTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="rock5b-ffmpeg-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.text = PATCH.read_text()
        cls.baseline = preimages(cls.text)
        source = Path(os.environ.get("ROCK5B_FFMPEG_SOURCE", str(CACHE)))
        cls.full_source = all((source / f).is_file() for f in (*FILES, "libavcodec/encode.c"))
        cls.harness = HARNESS.read_text()
        cls.wrappers = cls.harness.split("/* BEGIN PINNED WRAPPERS */\n", 1)[1].split(
            "\n/* END PINNED WRAPPERS */", 1)[0].strip()
        for name in WRAPPERS:
            function(cls.wrappers, name)
        cls.wrapper_source = (source / "libavcodec/encode.c").read_text() if cls.full_source else cls.wrappers
        if "ROCK5B_FFMPEG_SOURCE" in os.environ and not cls.full_source:
            raise AssertionError("ROCK5B_FFMPEG_SOURCE lacks the pinned encoder files")
        if cls.full_source:
            cls.baseline = {f: (source / f).read_text() for f in FILES}
        cls.results = {}
        for engine in ("git", "patch"):
            work = cls.work / engine
            for file, data in cls.baseline.items():
                path = work / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data)
            if engine == "git":
                checked("git", "apply", "--check", "--whitespace=error-all", str(PATCH), cwd=work)
                checked("git", "apply", "--whitespace=error-all", str(PATCH), cwd=work)
            else:
                cls.patch_dry = checked("patch", "--batch", "--forward", "--dry-run", "-p1", "-F0", "-i", str(PATCH), cwd=work)
                cls.patch_result = checked("patch", "--batch", "--forward", "-p1", "-F0", "-i", str(PATCH), cwd=work)
            cls.results[engine] = {f: (work / f).read_text() for f in FILES}

    def test_exact_targets_baselines_and_both_application_engines(self):
        self.assertEqual(self.results["git"], self.results["patch"])
        for result in (self.patch_dry, self.patch_result):
            self.assertNotRegex(result.stdout + result.stderr, r"(?i)fuzz|offset|reject|failed")
        self.assertFalse(list(self.work.rglob("*.rej")))
        self.assertIn(BASE, self.text)
        self.assertIn(MPP_BASE, self.text)
        self.assertIn("c9428bedaa45448d79c629f6be83a41257ac6167", self.text)
        targets = re.findall(r"^diff --git a/(\S+) b/\S+$", self.text, re.M)
        self.assertEqual(sorted(targets), sorted(FILES))

    def test_offline_context_also_contains_complete_executable_functions(self):
        # Even with a full local cache, exercise the no-cache route used by CI.
        work = self.work / "context"
        for file, data in preimages(self.text).items():
            path = work / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
        checked("git", "apply", "--check", "--whitespace=error-all", str(PATCH), cwd=work)
        checked("git", "apply", "--whitespace=error-all", str(PATCH), cwd=work)
        postimage = (work / FILES[0]).read_text()
        for name in FUNCTIONS:
            self.assertEqual(function(postimage, name),
                             function(self.results["git"][FILES[0]], name))
        for name in WRAPPERS:
            self.assertEqual(function(self.wrappers, name), function(self.wrapper_source, name))
        # No-cache Buildroot route too, not merely git's reconstructed postimage.
        offline = self.work / "offline-patch"
        for file, data in preimages(self.text).items():
            path = offline / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
        result = checked("patch", "--batch", "--forward", "-p1", "-F0", "-i", str(PATCH), cwd=offline)
        self.assertNotRegex(result.stdout + result.stderr, r"(?i)fuzz|offset|reject|failed")
        for file in FILES:
            self.assertEqual((work / file).read_text(), (offline / file).read_text())

    def test_actual_functions_under_address_and_undefined_sanitizers(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("host C compiler is unavailable; no dependencies installed")
        source = self.results["git"][FILES[0]]
        header = self.results["git"][FILES[1]]
        structs = "\n".join(re.search(rf"^typedef struct {name} \{{[\s\S]*?^\}} {name};",
                                     header, re.M)[0]
                            for name in ("MPPEncFrame", "RKMPPEncContext"))
        functions = "\n\n".join(function(source, name) for name in FUNCTIONS)
        harness = self.harness.replace("#define INSERT_STRUCTURES", structs)
        harness = harness.replace("#define INSERT_FUNCTIONS", functions)
        for name in WRAPPERS:
            # Compile the fixed source functions when present, identical offline snapshots otherwise.
            harness = harness.replace(function(self.wrappers, name), function(self.wrapper_source, name))
        generated = self.work / "lifetime.c"
        generated.write_text(harness)
        exe = self.work / "lifetime"
        checked(compiler, "-std=c11", "-O1", "-g", "-Wall", "-Wextra",
                "-Werror=implicit-function-declaration", "-fno-omit-frame-pointer",
                "-fno-pie", "-no-pie", "-fsanitize=address,undefined",
                str(generated), "-o", str(exe))
        env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
                   UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1")
        result = checked(str(exe), env=env)
        self.assertIn("RKMPP actual-function lifetime regressions passed", result.stdout)
        self.assertEqual(result.stderr, "")

        old = function(source, "rkmpp_encode_frame")
        broken_callback = harness.replace(old, UNBOUNDED_CALLBACK)
        self.assertNotEqual(harness, broken_callback)
        generated.write_text(broken_callback)
        checked(compiler, "-std=c11", "-O1", "-g", "-fno-omit-frame-pointer",
                "-fno-pie", "-no-pie", "-fsanitize=address,undefined",
                str(generated), "-o", str(exe))
        for scenario, evidence in (("limit", "queued=200 slots=200"),
                                   ("low-delay", "empty input BLOCK would hang")):
            with self.subTest(negative_control=scenario):
                broken = subprocess.run([str(exe), scenario], text=True, capture_output=True,
                                        timeout=10, env=env)
                self.assertNotEqual(broken.returncode, 0)
                self.assertIn(evidence, broken.stdout + broken.stderr)

        # A false successful no-packet EOS timeout is caught by actual draining_done semantics.
        timeout_guard = "return timeout == MPP_TIMEOUT_NON_BLOCK ? 0 : AVERROR_EXTERNAL;"
        self.assertEqual(harness.count(timeout_guard), 1)
        generated.write_text(harness.replace(timeout_guard, "return 0;"))
        checked(compiler, "-std=c11", "-O1", "-g", "-fno-omit-frame-pointer",
                "-fno-pie", "-no-pie", "-fsanitize=address,undefined",
                str(generated), "-o", str(exe))
        broken = subprocess.run([str(exe)], text=True, capture_output=True, timeout=10, env=env)
        self.assertNotEqual(broken.returncode, 0)
        self.assertIn("ret == AVERROR_EXTERNAL", broken.stderr)

        # Negative control: reintroducing the reported close-path ownership bug
        # must be caught by real ASan, not merely a source-text assertion.
        guard = "if (frame->mpp_frame && !frame->sent)"
        self.assertEqual(harness.count(guard), 1)
        generated.write_text(harness.replace(guard, "if (frame->mpp_frame)"))
        checked(compiler, "-std=c11", "-O1", "-g", "-fno-omit-frame-pointer",
                "-fno-pie", "-no-pie", "-fsanitize=address,undefined",
                str(generated), "-o", str(exe))
        broken = subprocess.run([str(exe)], text=True, capture_output=True,
                                timeout=60, env=env)
        self.assertNotEqual(broken.returncode, 0)
        self.assertIn("AddressSanitizer: heap-use-after-free", broken.stderr)


if __name__ == "__main__":
    unittest.main()
