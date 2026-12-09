"""Execute pinned MPP AV1 functions with mocked boundaries, including offline CI."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PATCH_DIR = ROOT / "buildroot-external/board/radxa/rock5b/patches/rockchip-mpp"
PATCH = PATCH_DIR / "0002-av1d-fix-reference-lifetime-after-reset.patch"
HARNESS = Path(__file__).with_name("av1_reference_harness.c")
BASE = "9b56348cc61393c84662e6d6dd78feae67773a36"
CACHE = Path("/tmp/haos-media-packages-9b56348c") / ("mpp-" + BASE)
SOURCE_FILE = "mpp/codec/dec/av1/av1d_parser.c"
SOURCE_SHA = "480b13d5a9786c46075aac675f6696d77113e151388a3fb0a6ebb145ba9c1ab7"
# Fixed against the archive whose SHA256 matches rockchip-mpp.hash, not derived
# from the patch under test. This prevents silently testing edited preimages.
FUNCTION_SHA = {
    "av1d_frame_unref": "88afdef15b2ab9723488776f12d8562f9c7527fec1639893dd98d7a5d4f5989c",
    "set_output_frame": "5c01b2cec48cf81c3f044565ad8bbd23238614d52cd84602778f15598ee1269e",
    "av1d_frame_ref": "c9a50104b095e9c3b15893f45d1e023c281513aaedcd2705da42dfa2f80dd240",
    "update_reference_list": "f63098dd18c55a3af07b93a7667b980d762fab919654d58080b1b29c91f42ffe",
    "av1d_parser_frame": "64c0bc77ab51a9064d5dff5b22795f580df6035e9266c74c953ab56e23bdf386",
    "av1d_paser_reset": "9072383fbdc5df3740bb0d600baf6031ab604876ff8f9cc97216aca2f0a1b0c5",
}
CASES = (
    "nonlast", "reset_indices", "repeat_reset", "partial_reset", "missing_show",
    "good_show", "missing_inter", "invalid_state", "invalid_index", "key_stale",
    "intra_stale", "good_inter", "missing_ref", "zero_ref", "negative_slot",
    "pin_error_cleanup", "cycles",
)
NEGATIVES = tuple(case for case in CASES if case not in ("good_show", "good_inter"))
GAP = "/* uncovered baseline: never compile this gap */\n"


def checked(*args, cwd=None):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=60)
    if result.returncode:
        raise AssertionError(f"{args}:\n{result.stdout}{result.stderr}")
    return result


def function(text, name):
    match = re.search(rf"^(?:static )?MPP_RET {re.escape(name)}\([\s\S]*?^\}}", text, re.M)
    if not match or GAP.strip() in match[0]:
        raise AssertionError(f"missing complete executable function: {name}")
    return match[0]


def preimage(text):
    """Rebuild original line positions from full function context, without cache."""
    targets = re.findall(r"^diff --git a/(\S+) b/(\S+)$", text, re.M)
    if targets != [(SOURCE_FILE, SOURCE_FILE)]:
        raise AssertionError("AV1 patch must only touch av1d_parser.c")
    lines = []
    for hunk in re.split(r"(?=^@@ )", text, flags=re.M)[1:]:
        header, *body = hunk.splitlines(keepends=True)
        match = re.match(r"@@ -(\d+),(\d+) \+(\d+),(\d+) @@", header)
        if not match:
            raise AssertionError("invalid hunk header")
        start, count, _, new_count = map(int, match.groups())
        old = [line[1:] for line in body if line.startswith((" ", "-"))]
        new = [line[1:] for line in body if line.startswith((" ", "+"))]
        if len(old) != count or len(new) != new_count:
            raise AssertionError("invalid hunk line count")
        if len(lines) > start - 1:
            raise AssertionError("overlapping hunks")
        lines.extend([GAP] * (start - 1 - len(lines)))
        lines.extend(old)
    baseline = "".join(lines)
    for name, digest in FUNCTION_SHA.items():
        if hashlib.sha256(function(baseline, name).encode()).hexdigest() != digest:
            raise AssertionError(f"changed pinned preimage: {name}")
    return baseline


def apply(work, engine, patch):
    if engine == "git":
        checked("git", "apply", "--check", "--whitespace=error-all", str(patch), cwd=work)
        checked("git", "apply", "--whitespace=error-all", str(patch), cwd=work)
        return ""
    output = ""
    for dry in (True, False):
        args = ["patch", "--batch", "--forward", "-p1", "-F0", "-i", str(patch)]
        if dry:
            args.append("--dry-run")
        result = checked(*args, cwd=work)
        output += result.stdout + result.stderr
    if re.search(r"fuzz|offset|reject|failed", output, re.I):
        raise AssertionError(output)
    return output


def compile_functions(work, source, label, patched):
    names = list(FUNCTION_SHA)
    if patched:
        names.insert(names.index("av1d_parser_frame"), "av1d_check_frame_refs")
    code = "\n\n".join(function(source, name) for name in names)
    template = HARNESS.read_text()
    if template.count("/* INSERT REAL MPP FUNCTIONS */") != 1:
        raise AssertionError("harness injection marker must be unique")
    path = work / (label + ".c")
    path.write_text(template.replace("/* INSERT REAL MPP FUNCTIONS */", code))
    compiler = shutil.which("gcc") or shutil.which("clang")
    if not compiler:
        raise AssertionError("C compiler is required; core lifecycle tests must not skip")
    binary = work / label
    checked(compiler, "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-fno-pie",
            "-no-pie", str(path), "-o", str(binary))
    return binary


def execute(binary, case):
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1:abort_on_error=1",
               UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1")
    return subprocess.run([str(binary), case], env=env, text=True,
                          capture_output=True, timeout=20)


class Rock5bAv1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="rock5b-av1-regression-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.text = PATCH.read_text()
        cls.baseline = preimage(cls.text)
        cls.postimages = {}
        # ALWAYS exercise the offline CI route, even if a full cache is present.
        for engine in ("git", "patch"):
            work = cls.work / ("offline-" + engine)
            path = work / SOURCE_FILE
            path.parent.mkdir(parents=True)
            path.write_text(cls.baseline)
            apply(work, engine, PATCH)
            cls.postimages[engine] = path.read_text()
        cls.original_binary = compile_functions(cls.work, cls.baseline, "original", False)
        cls.patched_binary = compile_functions(cls.work, cls.postimages["git"], "patched", True)
        cls.source = Path(os.environ.get("ROCK5B_MPP_SOURCE", str(CACHE)))
        cls.full_source = all((cls.source / f).is_file() for f in (
            SOURCE_FILE, "CMakeLists.txt", "mpp/codec/dec/av1/av1d_codec.c"))
        if "ROCK5B_MPP_SOURCE" in os.environ and not cls.full_source:
            raise AssertionError("ROCK5B_MPP_SOURCE must point to the pinned full MPP tree")

    def test_fixed_commit_and_minimal_target(self):
        self.assertIn("Pinned-base: rockchip-linux/mpp " + BASE, self.text)
        self.assertIn("Preimage-SHA256: " + SOURCE_SHA, self.text)
        self.assertEqual(re.findall(r"^diff --git a/(\S+) b/\S+$", self.text, re.M), [SOURCE_FILE])

    def test_offline_exact_git_and_buildroot_application(self):
        self.assertEqual(self.postimages["git"], self.postimages["patch"])
        self.assertFalse(list(self.work.rglob("*.rej")))
        for name in (*FUNCTION_SHA, "av1d_check_frame_refs"):
            function(self.postimages["git"], name)

    def test_original_valid_show_and_inter_controls(self):
        # Positive controls demonstrate that baseline failures are case-specific,
        # not a broken compiler, fixture, sanitizer runtime or universal crash.
        for case in ("good_show", "good_inter"):
            with self.subTest(case=case):
                result = execute(self.original_binary, case)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("PASS:" + case, result.stdout)

    def test_full_pinned_tree_exact_application_and_function_equivalence(self):
        if not self.full_source:
            self.skipTest("optional full-tree comparison absent; offline C lifecycle tests still run")
        original = (self.source / SOURCE_FILE).read_text()
        self.assertEqual(hashlib.sha256(original.encode()).hexdigest(), SOURCE_SHA)
        for name in FUNCTION_SHA:
            self.assertEqual(function(original, name), function(self.baseline, name))
        images = {}
        for engine in ("git", "patch"):
            work = self.work / ("full-" + engine)
            shutil.copytree(self.source, work)
            # Preserve the existing board patch and verify the complete series.
            for patch in sorted(PATCH_DIR.glob("*.patch")):
                apply(work, engine, patch)
            images[engine] = (work / SOURCE_FILE).read_text()
            for name in (*FUNCTION_SHA, "av1d_check_frame_refs"):
                self.assertEqual(function(images[engine], name), function(self.postimages["git"], name))
        self.assertEqual(images["git"], images["patch"])
        self.assertEqual(hashlib.sha256((self.source / SOURCE_FILE).read_bytes()).hexdigest(), SOURCE_SHA)
        # Also check the entire parser against real pinned MPP header types.
        work = self.work / "full-git"
        includes = sorted({str(path.parent) for path in work.rglob("*.h")})
        compiler = shutil.which("gcc") or shutil.which("clang")
        args = [compiler, "-std=gnu11", "-fsyntax-only", "-Werror=implicit-function-declaration"]
        for directory in includes:
            args.extend(["-I", directory])
        checked(*args, str(work / SOURCE_FILE))
        # Actually compile and run functions taken from the applied FULL file too.
        binary = compile_functions(self.work, images["git"], "full-patched", True)
        for case in CASES:
            with self.subTest(case=case):
                result = execute(binary, case)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("PASS:" + case, result.stdout)


def add_case(case, negative):
    def test(self):
        binary = self.original_binary if negative else self.patched_binary
        result = execute(binary, case)
        # Require reaching main: a sanitizer startup failure is NOT a control.
        self.assertIn("CASE:" + case, result.stderr, result.stdout + result.stderr)
        if negative:
            self.assertNotEqual(result.returncode, 0, "original unexpectedly passed " + case)
            self.assertNotIn("PASS:" + case, result.stdout)
            self.assertRegex(result.stderr, r"Assertion|runtime error:|ERROR: AddressSanitizer")
        else:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS:" + case, result.stdout)
            self.assertNotRegex(result.stderr, r"runtime error:|ERROR: AddressSanitizer")
    name = ("test_original_negative_" if negative else "test_patched_") + case
    test.__name__ = name
    setattr(Rock5bAv1Tests, name, test)


for _case in CASES:
    add_case(_case, False)
for _case in NEGATIVES:
    add_case(_case, True)


if __name__ == "__main__":
    unittest.main()
