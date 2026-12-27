"""Mock real RGA functions; no kernel, DMA, concurrency or IRQ-quiescence simulation."""

from pathlib import Path
import re
import unittest

from test_rock5b_rga import PATCHES, RGA, BACKPORT, checked, rga_diff, tree
import tempfile

PREFLIGHT = PATCHES / "rock5b-0004-video-rockchip-rga-preflight-dma32-staging.patch"
HARNESS = Path(__file__).with_name("rga_staging_harness.c")


def function(text, name):
    match = re.search(r"^(?:static [^\n]+\n)?(?:static )?[^\n]*\b" + name
                      + r"\([^;]*?\n\{[\s\S]*?^\}", text, re.M)
    if not match:
        raise AssertionError(f"missing real driver function {name}")
    return match[0]


class RgaStagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="rock5b-rga-staging-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.git_tree = cls.work / "git"
        cls.patch_tree = cls.work / "patch"
        cls.git_tree.mkdir()
        cls.patch_tree.mkdir()
        vendor = sorted(PATCHES.glob("rk3588-fwport-*.patch"))
        if len(vendor) != 109:
            raise AssertionError("expected the original 109-patch vendor series")
        # RGA is first added by 0001: reconstruct all its changes through 0109.
        # Own 0001 is ASoC-only, and has no RGA hunks to apply here.
        for patch in vendor:
            checked("git", "apply", f"--include={RGA}*", str(patch), cwd=cls.git_tree)
            diff = rga_diff(patch)
            if diff:
                checked("patch", "--batch", "--forward", "-p1", "-F0",
                        input=diff, cwd=cls.patch_tree)
        for work in (cls.git_tree, cls.patch_tree):
            if work == cls.git_tree:
                checked("git", "apply", str(BACKPORT), cwd=work)
            else:
                checked("patch", "--batch", "--forward", "-p1", "-F0",
                        "-i", str(BACKPORT), cwd=work)
        cls.before = tree(cls.git_tree)
        if cls.before != tree(cls.patch_tree):
            raise AssertionError("baseline application engines disagree")
        checked("git", "apply", "--check", "--whitespace=error-all",
                str(PREFLIGHT), cwd=cls.git_tree)
        checked("git", "apply", "--whitespace=error-all", str(PREFLIGHT), cwd=cls.git_tree)
        checked("patch", "--batch", "--forward", "--dry-run", "-p1", "-F0",
                "-i", str(PREFLIGHT), cwd=cls.patch_tree)
        cls.applied = checked("patch", "--batch", "--forward", "-p1", "-F0",
                              "-i", str(PREFLIGHT), cwd=cls.patch_tree)
        cls.after = tree(cls.git_tree)

    def test_dual_engines_no_fuzz_offsets_or_rejects(self):
        self.assertEqual(self.after, tree(self.patch_tree))
        self.assertNotRegex(self.applied.stdout + self.applied.stderr,
                            r"(?i)fuzz|offset|reject|failed")
        self.assertFalse(list(self.work.rglob("*.rej")))

    def test_incremental_scope_preserves_policy_and_lifetime_source(self):
        self.assertEqual(set(self.before), set(self.after))
        changed = {key for key in self.before if self.before[key] != self.after[key]}
        self.assertEqual(changed, {"rga_mm.c"})
        self.assertEqual(re.findall(r"^diff --git a/(\S+) b/\S+$",
                                    PREFLIGHT.read_text(), re.M), [RGA + "rga_mm.c"])
        # Exact unchanged source, not a regex claim of runtime lifetime safety.
        old = function(self.before["rga_mm.c"], "rga_mm_map_dma_buffer")
        new = function(self.after["rga_mm.c"], "rga_mm_map_dma_buffer")
        before_prefix, before_suffix = self.before["rga_mm.c"].split(old, 1)
        after_prefix, after_suffix = self.after["rga_mm.c"].split(new, 1)
        added_start = after_prefix.index("/* Mapped original pages classify staging")
        self.assertEqual(before_prefix, after_prefix[:added_start])
        self.assertEqual(before_suffix, after_suffix)
        self.assertRegex(self.after["include/rga_drv.h"],
                         r"#define DRIVER_REVISION_VERSION\s+13\b")

    def test_real_mapping_and_staging_with_host_sanitizers(self):
        mm = self.after["rga_mm.c"]
        dma = self.after["rga_dma_buf.c"]
        declarations = re.search(r"^#define RGA2_STAGE_MAX_SIZE[\s\S]*?"
                                 r"(?=^static void rga2_stage_update_peak)", mm, re.M)[0]
        dma_names = ("rga_dma_do_map_buf", "rga_dma_map_buf", "rga_dma_map_buf_pages",
                     "rga_dma_do_map_fd", "rga_dma_map_fd", "rga_dma_map_fd_pages",
                     "rga_dma_unmap_buf")
        mm_names = ("rga_mm_check_range_sgt", "rga_mm_check_contiguous_sgt",
                    "rga_mm_map_external_dma_buffer", "rga_mm_rga2_preflight_stage",
                    "rga_mm_map_dma_buffer_for_core", "rga_mm_map_dma_buffer",
                    "rga2_stage_update_peak", "rga2_stage_copy_from_origin",
                    "rga2_stage_copy_to_origin", "rga2_stage_reserve",
                    "rga2_stage_charge", "rga2_stage_uncharge", "rga2_stage_free",
                    "rga2_stage_get", "rga2_stage_job_succeeded", "rga2_stage_put",
                    "rga_mm_get_rga2_sgt")
        functions = "\n\n".join([function(dma, n) for n in dma_names]
                                 + [function(mm, n) for n in mm_names])
        harness = HARNESS.read_text().replace("/* DRIVER_FUNCTIONS */",
                                             declarations + "\n" + functions)
        test_c = self.work / "staging.c"
        test_c.write_text(harness)
        binary = self.work / "staging"
        # The unchanged vendor functions carry kernel-style signed comparisons
        # and one unused parameter; do not rewrite their source for host GCC.
        checked("cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                "-Wno-sign-compare", "-Wno-unused-parameter",
                "-fsanitize=address,undefined,bounds", "-fno-sanitize-recover=all",
                "-fno-omit-frame-pointer", "-fno-pie", "-no-pie",
                str(test_c), "-o", str(binary))
        result = checked(str(binary))
        self.assertIn("real RGA map/stage checks passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
