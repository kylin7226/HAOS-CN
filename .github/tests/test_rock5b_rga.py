"""Offline RGA backport regression; no full kernel, BSP or network needed."""

from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PATCHES = ROOT / "buildroot-external/board/radxa/rock5b/patches/linux"
RGA = "drivers/video/rockchip/rga3/"
BACKPORT = PATCHES / "rock5b-0002-video-rockchip-rga-backport-1.3.13-for-RK3588.patch"
CHANGED = {"include/rga.h", "include/rga_drv.h", "include/rga2_reg_info.h",
           "rga_drv.c", "rga2_reg_info.c", "rga_policy.c"}
SOURCES = (
    "488af9c8a1951a475feb9d204f44363beb045f72",
    "29075a4ec006b51d33c05a3ac66d3449a3d9a842",
    "9bf9dbb3e6146f43ae38432861d5de9dabeab180",
)


def run(*args, **kwargs):
    return subprocess.run(args, text=True, capture_output=True, **kwargs)


def checked(*args, **kwargs):
    result = run(*args, **kwargs)
    if result.returncode:
        raise AssertionError(f"{args}:\n{result.stdout}{result.stderr}")
    return result


def rga_diff(patch):
    # Rebuild only the RGA subtree without changing the vendored patches.
    blocks = re.split(r"(?=^diff --git )", patch.read_text(), flags=re.M)
    return "".join(block for block in blocks
                   if block.startswith(f"diff --git a/{RGA}"))


def tree(work):
    source = work / RGA
    return {str(path.relative_to(source)): path.read_text()
            for path in source.rglob("*") if path.is_file()}


def function(text, name):
    match = re.search(rf"^static (?:void|int|bool) {name}\([\s\S]*?^\}}", text, re.M)
    if match is None:
        raise AssertionError(f"missing driver function: {name}")
    return match[0]


class RgaBackportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="rock5b-rga-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.git_tree = cls.work / "git"
        cls.patch_tree = cls.work / "patch"
        cls.git_tree.mkdir()
        cls.patch_tree.mkdir()
        vendor = sorted(PATCHES.glob("rk3588-fwport-*.patch"))
        if len(vendor) != 109:
            raise AssertionError(f"expected unmodified 109-patch series, got {len(vendor)}")
        for patch in vendor:
            checked("git", "apply", f"--include={RGA}*", str(patch), cwd=cls.git_tree)
            diff = rga_diff(patch)
            if diff:
                checked("patch", "--batch", "--forward", "-p1", "-F0",
                        input=diff, cwd=cls.patch_tree)
        cls.before = tree(cls.git_tree)
        if cls.before != tree(cls.patch_tree):
            raise AssertionError("git apply and patch -F0 disagree on the vendor RGA tree")
        # The new patch is applied in full, without filtering, with both engines.
        checked("git", "apply", "--check", "--whitespace=error-all",
                str(BACKPORT), cwd=cls.git_tree)
        checked("git", "apply", "--whitespace=error-all", str(BACKPORT), cwd=cls.git_tree)
        checked("patch", "--batch", "--forward", "--dry-run", "-p1", "-F0",
                "-i", str(BACKPORT), cwd=cls.patch_tree)
        cls.patch_result = checked("patch", "--batch", "--forward", "-p1", "-F0",
                                   "-i", str(BACKPORT), cwd=cls.patch_tree)
        cls.after = tree(cls.git_tree)

    def test_both_application_engines_agree_without_fuzz_or_offsets(self):
        self.assertEqual(self.after, tree(self.patch_tree))
        self.assertNotRegex(self.patch_result.stdout + self.patch_result.stderr,
                            r"(?i)fuzz|offset|reject|failed")
        self.assertFalse(list(self.work.rglob("*.rej")))

    def test_only_six_files_change_and_sources_are_recorded(self):
        self.assertEqual(set(self.before), set(self.after))
        changed = {name for name in self.before if self.before[name] != self.after[name]}
        self.assertEqual(changed, CHANGED)
        patch = BACKPORT.read_text()
        targets = re.findall(r"^diff --git a/(\S+) b/\S+$", patch, re.M)
        self.assertEqual(set(targets), {RGA + name for name in CHANGED})
        self.assertEqual(len(targets), 6)
        readme = (PATCHES / "README").read_text()
        for commit in SOURCES:
            url = "https://github.com/rockchip-linux/kernel/commit/" + commit
            self.assertIn(url, patch)
            self.assertIn(url, readme)

    def test_version_macros_and_ioctl_remain_consistent(self):
        header = self.after["include/rga_drv.h"]
        driver = self.after["rga_drv.c"]
        self.assertNotIn("DRIVER_MAJOR_VERISON", header + driver)
        for name, value in (("MAJOR", 1), ("MINOR", 3), ("REVISION", 13)):
            self.assertRegex(header, rf"#define DRIVER_{name}_VERSION\s+{value}\b")
            self.assertIn(f"driver_version.{name.lower()} = DRIVER_{name}_VERSION;", driver)
        self.assertIn("driver_version.str, DRIVER_VERSION, sizeof(driver_version.str)", driver)
        self.assertEqual(driver, self.before["rga_drv.c"].replace(
            "DRIVER_MAJOR_VERISON", "DRIVER_MAJOR_VERSION"))
        # The misspelled public ioctl name is ABI, unlike the private version macro.
        self.assertIn("#define RGA_IOC_GET_DRVIER_VERSION", self.after["include/rga.h"])

    def test_new_bit_is_unique_and_no_hardware_table_enables_it(self):
        header = self.after["include/rga.h"]
        features = re.search(r"/\* RGA feature \*/[\s\S]*?^\};", header, re.M)[0]
        bits = re.findall(r"(RGA_\w+)\s*=\s*0x1\s*<<\s*(\d+)", features)
        self.assertEqual(dict(bits)["RGA_FULL_CSC_10BIT"], "17")
        self.assertEqual(len(bits), len({bit for _, bit in bits}))
        hardware = self.after["rga_hw_config.c"]
        self.assertEqual(hardware, self.before["rga_hw_config.c"])
        self.assertNotIn("RGA_FULL_CSC_10BIT", hardware)
        for name in ("rga3_data", "rga2e_data", "rga2p_iommu_data"):
            self.assertIn(f"struct rga_hw_data {name}", hardware)
        added = "\t/* Register layout capability; not enabled on RK3588. */\n" \
                "\tRGA_FULL_CSC_10BIT\t\t= 0x1 << 17,\n"
        self.assertEqual(header.replace(added, ""), self.before["include/rga.h"])

    def test_forward_port_hardening_is_preserved(self):
        for name in self.before.keys() - CHANGED:
            with self.subTest(file=name):
                self.assertEqual(self.after[name], self.before[name])
        policy = self.after["rga_policy.c"]
        self.assertEqual(policy, self.before["rga_policy.c"].replace(
            "!(data->feature & RGA_FULL_CSC)",
            "!(data->feature & (RGA_FULL_CSC | RGA_FULL_CSC_10BIT))"))
        self.assertIn("(feature & data->feature) != feature", policy)
        self.assertIn("data == &rga3_data", function(policy, "rga_check_csc"))
        # No command generation, task snapshot, MMU or stride fix may be lost.
        old = self.before["rga2_reg_info.c"]
        new = self.after["rga2_reg_info.c"]
        for name in ("rga2_set_reg_full_csc", "rga2_set_reg"):
            old = old.replace(function(old, name), "")
            new = new.replace(function(new, name), "")
        new = new.replace("\n\n" + function(new, "rga2_set_reg_default_full_csc"), "")
        self.assertEqual(old, new)
        old_set = function(self.before["rga2_reg_info.c"], "rga2_set_reg")
        new_set = function(self.after["rga2_reg_info.c"], "rga2_set_reg")
        self.assertEqual(new_set, old_set.replace(
            "\t\trga2_set_reg_full_csc(job, scheduler);",
            "\t\trga2_set_reg_full_csc(job, scheduler);\n"
            "\telse\n\t\trga2_set_reg_default_full_csc(scheduler);"))

    def test_compiled_csc_masks_clipping_offsets_version_and_policy(self):
        header = self.after["include/rga.h"]
        reg_header = self.after["include/rga2_reg_info.h"]
        definitions = "\n".join(re.findall(
            r"^#define (?:[ms]_RGA2_FULL_CSC\w*|RGA2_DST_CSC_\w+)\b[^\n]*",
            reg_header, re.M))
        definitions += "\n" + "\n".join(re.findall(
            r"^#define RGA_MODE_CSC_\w+[^\n]*", header, re.M))
        for name, value in re.findall(
                r"^\s*(RGA_(?:FULL_CSC\w*|[YR]2[YR]_\w+))\s*=\s*([^,\n]+),", header, re.M):
            definitions += f"\n#define {name} ({value})"
        structs = "\n".join(re.search(rf"^struct {name} \{{[\s\S]*?^\}};", header, re.M)[0]
                            for name in ("rga_csc_coe", "rga_full_csc", "rga_csc_range", "rga_csc_clip"))
        version = re.search(r"^#define STR_HELPER[\s\S]*?(?=^/\* time limit)",
                            self.after["include/rga_drv.h"], re.M)[0]
        ioctl = re.search(r"^\s*driver_version.major = [\s\S]*?strncpy\([^;]+;",
                          self.after["rga_drv.c"], re.M)[0]
        source = self.after["rga2_reg_info.c"]
        functions = "\n".join(function(source, name) for name in
                              ("rga2_set_reg_full_csc", "rga2_set_reg_default_full_csc"))
        # Execute the actual selection branch, not a hand-written model.
        branch = re.search(r"\tif \(job->full_csc.flag\)[\s\S]*?"
                           r"rga2_set_reg_default_full_csc\(scheduler\);",
                           function(source, "rga2_set_reg"))[0]
        harness = "\n".join(("#include <assert.h>\n#include <stdint.h>\n#include <stdbool.h>\n"
                              "#include <string.h>\n#include <limits.h>", definitions, structs, version,
                              HOST_TYPES, functions,
                              function(self.after["rga_policy.c"], "rga_check_csc"),
                              "static void submit_csc(struct rga_job *job, struct rga_scheduler_t *scheduler) {\n"
                              + branch + "\n}",
                              "static void check_version(void) {\n"
                              "struct { unsigned major, minor, revision; char str[16]; } driver_version = {0};\n"
                              + ioctl + "\nassert(driver_version.major == 1);\n"
                              "assert(driver_version.minor == 3 && driver_version.revision == 13);\n"
                              "assert(strcmp(driver_version.str, \"1.3.13\") == 0);\n}", HOST_CHECKS))
        test_c = self.work / "csc.c"
        test_c.write_text(harness)
        binary = self.work / "csc"
        checked("cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=undefined,bounds", "-fno-sanitize-recover=all",
                str(test_c), "-o", str(binary))
        checked(str(binary))


HOST_TYPES = r"""
struct rga_hw_data { uint32_t feature, csc_y2r_mode, csc_r2y_mode; };
static const struct rga_hw_data rga3_data = {0, 7, 7};
struct rga_req { uint32_t yuv2rgb_mode; struct rga_full_csc full_csc; };
struct rga_job { struct rga_full_csc full_csc; struct rga_csc_clip full_csc_clip; };
struct rga_scheduler_t { const struct rga_hw_data *data; uint32_t regs[0x100 / 4]; };
static void rga_write(uint32_t value, uint32_t reg, struct rga_scheduler_t *scheduler)
{
    assert(reg % 4 == 0 && reg < sizeof(scheduler->regs));
    scheduler->regs[reg / 4] = value;
}
"""

HOST_CHECKS = r"""
static void check_layout(uint32_t feature)
{
    struct rga_hw_data data = {feature, 7, 7};
    struct rga_scheduler_t scheduler = {.data = &data};
    struct rga_job job = {0};
    struct rga_csc_coe *coes[] = {&job.full_csc.coe_y, &job.full_csc.coe_u, &job.full_csc.coe_v};
    const uint32_t regs[3][4] = {
        {RGA2_DST_CSC_00, RGA2_DST_CSC_01, RGA2_DST_CSC_02, RGA2_DST_CSC_OFF0},
        {RGA2_DST_CSC_10, RGA2_DST_CSC_11, RGA2_DST_CSC_12, RGA2_DST_CSC_OFF1},
        {RGA2_DST_CSC_20, RGA2_DST_CSC_21, RGA2_DST_CSC_22, RGA2_DST_CSC_OFF2},
    };
    const int32_t offsets[] = {0, -1, 0x1fffff, 0x200000, 0x7fffff, 0x800000,
                              -0x200000, -0x800000, INT32_MIN, INT32_MAX};
    const uint32_t mask = (feature & RGA_FULL_CSC_10BIT) ? 0x7fffffU : 0x1fffffU;
    const bool tenbit = (feature & RGA_FULL_CSC_10BIT) != 0;
    job.full_csc.flag = 1;
    /* Include values outside both clip widths, plus minima with bit 7 set. */
    job.full_csc_clip.y.max = 0x2db;
    job.full_csc_clip.y.min = 0x1a5;
    job.full_csc_clip.uv.max = 0xffff;
    job.full_csc_clip.uv.min = 0x3b2;
    for (int c = INT16_MIN; c <= INT16_MAX; c++) {
        int16_t values[3][3];
        for (unsigned row = 0; row < 3; row++) {
            for (unsigned col = 0; col < 3; col++)
                values[row][col] = (int16_t)(((c - INT16_MIN + (int)(row * 3 + col)) % 65536) + INT16_MIN);
            coes[row]->r_v = values[row][0];
            coes[row]->g_y = values[row][1];
            coes[row]->b_u = values[row][2];
        }
        submit_csc(&job, &scheduler);
        for (unsigned row = 0; row < 3; row++) {
            for (unsigned col = 0; col < 3; col++) {
                uint32_t clip = 0;
                if (tenbit && row < 2 && col < 2) {
                    const struct rga_csc_range *range = row ? &job.full_csc_clip.uv : &job.full_csc_clip.y;
                    clip = ((uint32_t)(col ? range->min : range->max) & 0x3ffU) << 16;
                } else if (!tenbit && row == 0 && col < 2) {
                    const struct rga_csc_range *range = col ? &job.full_csc_clip.uv : &job.full_csc_clip.y;
                    clip = (((uint32_t)range->max & 0xffU) << 16) |
                           (((uint32_t)range->min & 0xffU) << 24);
                }
                assert(scheduler.regs[regs[row][col] / 4] == (((uint32_t)values[row][col] & 0x1fffU) | clip));
            }
        }
    }
    const unsigned offset_count = sizeof(offsets) / sizeof(offsets[0]);
    for (unsigned i = 0; i < offset_count; i++) {
        for (unsigned row = 0; row < 3; row++)
            coes[row]->off = offsets[(i + row) % offset_count];
        submit_csc(&job, &scheduler);
        for (unsigned row = 0; row < 3; row++)
            assert(scheduler.regs[regs[row][3] / 4] == ((uint32_t)offsets[(i + row) % offset_count] & mask));
    }
    job.full_csc.flag = 0;
    submit_csc(&job, &scheduler);
    if (tenbit) {
        assert(scheduler.regs[RGA2_DST_CSC_00 / 4] == 0x03ff0000U);
        assert(scheduler.regs[RGA2_DST_CSC_01 / 4] == 0);
        assert(scheduler.regs[RGA2_DST_CSC_10 / 4] == 0x03ff0000U);
        assert(scheduler.regs[RGA2_DST_CSC_11 / 4] == 0);
    } else {
        assert(scheduler.regs[RGA2_DST_CSC_00 / 4] == 0x00ff0000U);
        assert(scheduler.regs[RGA2_DST_CSC_01 / 4] == 0x00ff0000U);
    }
}

static void check_policy(void)
{
    struct rga_req req = {0};
    struct rga_hw_data data = {0, 7, 7};
    req.full_csc.flag = 1;
    assert(!rga_check_csc(&data, &req));
    data.feature = RGA_FULL_CSC;
    assert(rga_check_csc(&data, &req));
    data.feature = RGA_FULL_CSC_10BIT;
    assert(rga_check_csc(&data, &req));
    req.yuv2rgb_mode = RGA_R2Y_BT709_LIMIT;
    assert(rga_check_csc(&rga3_data, &req));
    req.yuv2rgb_mode = RGA_R2Y_BT601_LIMIT;
    assert(!rga_check_csc(&rga3_data, &req));
    data.csc_r2y_mode = 0;
    assert(!rga_check_csc(&data, &req));
}

int main(void)
{
    assert(m_RGA2_FULL_CSC_COEF == 0x1fffU);
    assert(m_RGA2_FULL_CSC_CLIP_MAX == 0x00ff0000U);
    assert(m_RGA2_FULL_CSC_CLIP_MIN == 0xff000000U);
    assert(m_RGA2_FULL_CSC_10BIT_CLIP == 0x03ff0000U);
    assert(m_RGA2_FULL_CSC_OFFSET == 0x1fffffU);
    assert(m_RGA2_FULL_CSC_OFFSET_10BIT == 0x7fffffU);
    assert(s_RGA2_FULL_CSC_CLIP_MIN(0xffff) == 0xff000000U);
    check_version();
    check_layout(RGA_FULL_CSC);
    check_layout(RGA_FULL_CSC_10BIT);
    check_policy();
    return 0;
}
"""


if __name__ == "__main__":
    unittest.main()
