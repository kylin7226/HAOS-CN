"""JPEG subtree and actual-function mock tests, not kernel/DTB builds or board validation."""
from pathlib import Path
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BOARD = ROOT / "buildroot-external/board/radxa/rock5b"
PATCHES = BOARD / "patches/linux"
KERNEL = PATCHES / "rock5b-0003-media-rockchip-add-rk3588-vepu2-jpeg.patch"
MPP = BOARD / "patches/rockchip-mpp/0001-jpege-select-vepu2-hal-for-jpeg-client.patch"
DIR = "drivers/video/rockchip/mpp/"
DTS = "arch/arm64/boot/dts/rockchip/rk3588-rock-5b.dtsi"
BSP = "b4ef083dc0c3608e744deabb43dc6b781aadbe6e"
MPP_COMMIT = "9b56348cc61393c84662e6d6dd78feae67773a36"

# Exact v6.18.58 upstream file, kept here as the small offline application seed.
# https://github.com/gregkh/linux/blob/v6.18.58/arch/arm64/boot/dts/rockchip/rk3588-rock-5b.dtsi
UPSTREAM_BOARD = '''// SPDX-License-Identifier: (GPL-2.0+ OR MIT)

/dts-v1/;

#include "rk3588-rock-5b-5bp-5t.dtsi"

/ {
	analog-sound {
		compatible = "audio-graph-card";
		label = "rk3588-es8316";

		widgets = "Microphone", "Mic Jack",
			  "Headphone", "Headphones";

		routing = "MIC2", "Mic Jack",
			  "Headphones", "HPOL",
			  "Headphones", "HPOR";

		dais = <&i2s0_8ch_p0>;
		hp-det-gpios = <&gpio1 RK_PD5 GPIO_ACTIVE_HIGH>;
		pinctrl-names = "default";
		pinctrl-0 = <&hp_detect>;
	};

	leds {
		compatible = "gpio-leds";
		pinctrl-names = "default";
		pinctrl-0 = <&led_rgb_b>;

		led_rgb_b {
			function = LED_FUNCTION_STATUS;
			color = <LED_COLOR_ID_BLUE>;
			gpios = <&gpio0 RK_PB7 GPIO_ACTIVE_HIGH>;
			linux,default-trigger = "heartbeat";
		};
	};

	rfkill {
		compatible = "rfkill-gpio";
		label = "rfkill-m2-wlan";
		radio-type = "wlan";
		shutdown-gpios = <&gpio4 RK_PA2 GPIO_ACTIVE_HIGH>;
	};
};

&hdmi_receiver {
	hpd-gpios = <&gpio1 RK_PC6 GPIO_ACTIVE_LOW>;
	status = "okay";
};

&pinctrl {
	hdmirx {
		hdmirx_hpd: hdmirx-5v-detection {
			rockchip,pins = <1 RK_PC6 RK_FUNC_GPIO &pcfg_pull_none>;
		};
	};

	leds {
		led_rgb_b: led-rgb-b {
			rockchip,pins = <0 RK_PB7 RK_FUNC_GPIO &pcfg_pull_none>;
		};
	};

	pcie2 {
		pcie2_0_vcc3v3_en: pcie2-0-vcc-en {
			rockchip,pins = <1 RK_PD2 RK_FUNC_GPIO &pcfg_pull_none>;
		};
	};

	sound {
		hp_detect: hp-detect {
			rockchip,pins = <1 RK_PD5 RK_FUNC_GPIO &pcfg_pull_none>;
		};
	};
};

&usb_host2_xhci {
	status = "okay";
};

&vcc3v3_pcie2x1l0 {
	gpios = <&gpio1 RK_PD2 GPIO_ACTIVE_HIGH>;
	pinctrl-names = "default";
	pinctrl-0 = <&pcie2_0_vcc3v3_en>;
	status = "okay";
};
'''


def checked(*args, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise AssertionError(f"{args}:\n{result.stdout}{result.stderr}")
    return result


def relevant(patch):
    return "".join(block for block in re.split(r"(?=^diff --git )", patch.read_text(), flags=re.M)
                   if block.startswith(f"diff --git a/{DIR}") or
                   block.startswith(f"diff --git a/{DTS} "))


def tree(work):
    return {str(p.relative_to(work)): p.read_text() for p in work.rglob("*") if p.is_file()}


def func(text, name):
    match = re.search(rf"^(?:static )?[^\n;]*\b{name}\([^;]*?^\{{[\s\S]*?^\}}", text, re.M)
    if not match:
        raise AssertionError(f"missing function {name}")
    return match[0]


def new_hunks(patch):
    lines = []
    active = False
    for line in patch.read_text().splitlines(True):
        if line.startswith("@@"):
            active = True
        elif line.startswith("diff --git "):
            active = False
        elif active and line[:1] in (" ", "+"):
            lines.append(line[1:])
    return "".join(lines)


class JpegTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="rock5b-jpeg-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        cls.git_tree = cls.work / "git"
        cls.patch_tree = cls.work / "patch"
        for work in (cls.git_tree, cls.patch_tree):
            (work / DTS).parent.mkdir(parents=True)
            (work / DTS).write_text(UPSTREAM_BOARD)
        vendor = sorted(PATCHES.glob("rk3588-fwport-*.patch"))
        if len(vendor) != 109:
            raise AssertionError("expected unchanged 109-patch vendor series")
        for patch in vendor:
            checked("git", "apply", f"--include={DIR}*", f"--include={DTS}",
                    str(patch), cwd=cls.git_tree)
            diff = relevant(patch)
            if diff:
                checked("patch", "--batch", "--forward", "-p1", "-F0", input=diff,
                        cwd=cls.patch_tree)
        cls.before = tree(cls.git_tree)
        if cls.before != tree(cls.patch_tree):
            raise AssertionError("vendor application engines disagree")
        # Own 0001/0002 have no MPP/DTS changes. Check that scope explicitly.
        for name in ("rock5b-0001-*", "rock5b-0002-*"):
            for patch in PATCHES.glob(name):
                if relevant(patch):
                    raise AssertionError("own earlier patch now changes JPEG prerequisites")
        checked("git", "apply", "--check", "--whitespace=error-all", str(KERNEL), cwd=cls.git_tree)
        checked("git", "apply", "--whitespace=error-all", str(KERNEL), cwd=cls.git_tree)
        checked("patch", "--batch", "--forward", "--dry-run", "-p1", "-F0", "-i",
                str(KERNEL), cwd=cls.patch_tree)
        cls.patch_result = checked("patch", "--batch", "--forward", "-p1", "-F0", "-i",
                                   str(KERNEL), cwd=cls.patch_tree)
        cls.after = tree(cls.git_tree)
        cls.driver = cls.after[DIR + "mpp_vepu2_jpeg.c"]

    def test_application_engines_and_scope(self):
        self.assertEqual(self.after, tree(self.patch_tree))
        self.assertNotRegex(self.patch_result.stdout + self.patch_result.stderr,
                            r"(?i)fuzz|offset|reject|failed")
        changed = {n for n in self.after if self.after[n] != self.before.get(n)}
        self.assertEqual(changed, {DTS, DIR + "Kconfig", DIR + "Makefile",
                                  DIR + "mpp_service.c", DIR + "mpp_vepu2_jpeg.c"})
        self.assertEqual(hashlib.sha256(UPSTREAM_BOARD.encode()).hexdigest(),
                         "b9f70777574d69eb242b6ea99ea64efc20387d2b1b4670995777fb8266f2c6ea")
        self.assertIn(BSP, KERNEL.read_text())
        self.assertIn("v6.18.58", KERNEL.read_text())
        self.assertIn(MPP_COMMIT, MPP.read_text())
        self.assertIn("CONFIG_ROCKCHIP_MPP_VEPU2_JPEG=y", (BOARD / "kernel.config").read_text())
        self.assertIn("CONFIG_ROCKCHIP_MPP_VEPU2_JPEG", self.after[DIR + "Makefile"])
        self.assertIn("HAS_VEPU2\tIS_ENABLED(CONFIG_ROCKCHIP_MPP_VEPU2_JPEG)",
                      self.after[DIR + "mpp_service.c"])

    def test_dts_one_owner_and_fixed_resources(self):
        dts = self.after[DTS]
        for index in (1, 2, 3):
            self.assertNotIn(f"&vepu121_{index}", dts)
        core = re.search(r"&vepu121_0 \{[\s\S]*?\n\};", dts)[0]
        self.assertIn('compatible = "rockchip,vpu-jpege-core";', core)
        self.assertNotIn("rockchip,rk3588-vepu121", core)
        self.assertIn("jpege0 = &vepu121_0;", dts)
        self.assertIn("&vepu121_0_mmu", dts)
        self.assertIn("rockchip,taskqueue-node = <2>;", core)
        self.assertIn("rockchip,ccu = <&jpege_ccu>;", core)
        self.assertIn("rockchip,srv = <&mpp_srv>;", core)
        self.assertIn("0xfdba0c10 0x0 0x4", core)
        reg = re.search(r"reg = <([^>]+)>, <([^>]+)>;", core)
        main, cache = ([int(v, 16) for v in group.split()] for group in reg.groups())
        self.assertEqual(main, [0, 0xfdba0000, 0, 0x800])
        self.assertEqual(cache, [0, 0xfdba0c10, 0, 4])
        self.assertLessEqual(main[1] + main[3], 0xfdba0800)
        self.assertGreaterEqual(cache[1], 0xfdba0800 + 0x40)
        self.assertNotIn("mpp_iommu_shared_domain", self.driver)
        self.assertNotIn("->domain =", self.driver)
        self.assertNotIn('compatible = "rockchip,vpu-encoder-v2"', dts)

    def test_lifecycle_and_no_fake_legacy_client(self):
        source = self.driver
        self.assertIn(".device_type = MPP_DEVICE_VEPU2_JPEG,", source)
        self.assertNotIn(".device_type = MPP_DEVICE_VEPU2,", source)
        self.assertIn(".trans_count = ARRAY_SIZE(vepu_jpeg_trans)", source)
        probe = func(source, "vepu_jpeg_probe")
        self.assertLess(probe.index("devm_request_irq"), probe.index("mpp_dev_register_srv"))
        self.assertIn("goto detach;", probe)
        self.assertIn("mpp_dev_remove(mpp)", probe)
        self.assertIn("platform_device_put(pdev)", func(source, "vepu_jpeg_attach_ccu"))
        self.assertIn("of_node_put(np)", func(source, "vepu_jpeg_attach_ccu"))
        self.assertIn("DL_FLAG_AUTOREMOVE_CONSUMER", source)
        self.assertIn(".suppress_bind_attrs = true", source)
        suspend = func(source, "vepu_jpeg_runtime_suspend")
        self.assertIn('!of_device_is_compatible(dev->of_node, "rockchip,vpu-jpege-ccu")', suspend)
        isr = func(source, "vepu_jpeg_isr")
        self.assertRegex(isr, r"mpp_task_finish\(mt->session, mt\);\s+return IRQ_HANDLED;")
        self.assertNotIn("mpp_dma_find_buffer_fd", source)
        common = self.after[DIR + "mpp_common.c"]
        worker = func(common, "try_process_running_task")
        self.assertLess(worker.index("cancel_delayed_work_sync"), worker.index("mpp->dev_ops->isr"))
        self.assertLess(worker.index("mpp_iommu_quiesce_fault_handler"), worker.index("mpp->dev_ops->isr"))
        self.assertIn("mpp->irq_status = 0;", worker)

    def compile_run(self, name, source, extra_flags=()):
        if not shutil.which("cc"):
            self.skipTest("host C compiler unavailable")
        c = self.work / f"{name}.c"
        exe = self.work / name
        c.write_text(source)
        checked("cc", "-std=gnu11", "-O1", "-g", "-Wall", "-Werror",
                "-Wno-unused-function", "-Wno-unused-variable", "-Wno-sign-compare",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-no-pie",
                *extra_flags, str(c), "-o", str(exe))
        checked(str(exe), env={**os.environ, "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1",
                               "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"})

    def kernel_harness(self):
        prefix = self.driver[self.driver.index("#define VEPU2_REG_NUM"):
                             self.driver.index("static int vepu_jpeg_check_req")]
        names = ("vepu_jpeg_check_req", "vepu_jpeg_extract", "vepu_jpeg_dma_extent",
                 "vepu_jpeg_input_extents", "vepu_jpeg_translate", "vepu_jpeg_alloc_task", "vepu_jpeg_prepare",
                 "vepu_jpeg_run", "vepu_jpeg_irq", "vepu_jpeg_isr", "vepu_jpeg_finish",
                 "vepu_jpeg_result", "vepu_jpeg_free_task", "vepu_jpeg_reset")
        common = self.after[DIR + "mpp_common.c"]
        functions = "\n\n".join(func(common, n) for n in
                                 ("mpp_extract_reg_offset_info", "mpp_translate_reg_offset_info"))
        functions += "\n\n" + prefix + "\n\n" + "\n\n".join(func(self.driver, n) for n in names)
        harness = (ROOT / ".github/tests/jpeg_kernel_harness.c").read_text()
        extracted = set(re.findall(r"^(?:static )?[^\n;]*\b(vepu_jpeg_\w+)\([^;]*?^\{",
                                   functions, re.M))
        self.assertEqual(extracted, set(names))
        return harness.replace("/* DRIVER_TYPES_AND_FUNCTIONS */", functions)

    def test_executed_jpeg_requests_irq_stream_extent_and_lifetime(self):
        self.compile_run("kernel-mock", self.kernel_harness())

    def test_executed_pinned_hal_input_geometry_and_offsets(self):
        cache = Path("/tmp/haos-media-packages-9b56348c") / f"mpp-{MPP_COMMIT}"
        hal_path = cache / "mpp/hal/vpu/jpege/hal_jpege_vepu2_v2.c"
        common_path = cache / "mpp/hal/vpu/common/vepu_common.c"
        if not hal_path.exists() or not common_path.exists():
            self.skipTest("pinned HAL cache unavailable; offline kernel matrix still runs")
        hal = hal_path.read_text()
        self.assertEqual(hashlib.sha256(hal_path.read_bytes()).hexdigest(),
                         "19e1108fa365c4fe2da99b7dadae17001a0cfdc0a05888fcb3ecdfd9898718f3")
        self.assertIn("ctx->reg_size = sizeof(RK_U32) * VEPU_JPEGE_VEPU2_NUM_REGS;",
                      func(hal, "hal_jpege_vepu2_init"))
        for name in ("hal_jpege_vepu2_start", "hal_jpege_vepu2_part_start", "multi_core_start"):
            start = func(hal, name)
            self.assertIn("wr_cfg.size = reg_size;", start)
            self.assertIn("wr_cfg.offset = 0;", start)
            self.assertIn("reg_size = ctx->reg_size;", start)
        gen = func(hal, "hal_jpege_vepu2_gen_regs")
        self.assertIn("memset(regs, 0, sizeof(RK_U32) * VEPU_JPEGE_VEPU2_NUM_REGS);", gen)
        for index in (56, 57, 63, 64, 78, 81):
            self.assertNotRegex(hal, rf"regs\[{index}\]\s*=")
        header_path = common_path.with_suffix(".h")
        for path, digest in ((common_path, "3d586c45de87e8239d8fbd453d8af4d13a2af13f18b0da1c29b72dbd0c8d0434"),
                             (header_path, "1eb8a96d002829afa7f52a99684c724e11a20a779e315f071d3c71ec383224ce")):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
        actual_common = Path("/tmp/haos-jpeg-port/tree") / DIR / "mpp_common.c"
        donor = Path("/tmp/haos-jpeg-port/bsp/mpp_vepu2.c")
        if actual_common.exists():
            self.assertEqual(actual_common.read_text(), self.after[DIR + "mpp_common.c"])
        if donor.exists():
            table = re.search(r"trans_tbl_default\[\]\s*=\s*\{([^}]+)\}", donor.read_text())[1]
            jpeg = re.search(r"vepu_jpeg_fds\[\]\s*=\s*\{([^}]+)\}", self.driver)[1]
            self.assertEqual(re.findall(r"\d+", table), re.findall(r"\d+", jpeg))
        common = common_path.read_text()
        common = common[common.index("static VepuFormatCfg vepu_yuv_cfg"):]
        stubs = r'''
#define TEST_PINNED_HAL 1
#include "vepu_common.h"
#include "jpege_syntax.h"
#define MPP_ALIGN(x, a) (((x) + (a) - 1) & ~((a) - 1))
#define MPP_ALIGN_GEN(x, a) ((((x) + (a) - 1) / (a)) * (a))
#define MPP_SWAP(t, a, b) do { t tmp = a; a = b; b = tmp; } while (0)
#define mpp_err_f(...) ((void)0)
#define mpp_log(...) ((void)0)
#define mpp_assert(x) assert(x)
#define hal_jpege_dbg_func(...) ((void)0)
#define VEPU_JPEGE_VEPU2_NUM_REGS 184
#define VEPU2_REG_INPUT_Y 48
#define VEPU2_REG_INPUT_U 49
#define VEPU2_REG_INPUT_V 50
struct HalBuffer { int fd; size_t size; unsigned char data[4096]; };
void *mpp_buffer_get_ptr_with_caller(MppBuffer b, const char *caller)
{ (void)caller; return ((struct HalBuffer *)b)->data; }
int mpp_buffer_get_fd_with_caller(MppBuffer b, const char *caller)
{ (void)caller; return ((struct HalBuffer *)b)->fd; }
size_t mpp_buffer_get_size_with_caller(MppBuffer b, const char *caller)
{ (void)caller; return ((struct HalBuffer *)b)->size; }
MPP_RET mpp_buffer_sync_end_f(MppBuffer b, RK_S32 ro, const char *caller)
{ (void)b; (void)ro; (void)caller; return MPP_OK; }
typedef void *JpegeBits;
typedef void *MppDev;
typedef struct { RK_U8 qtables[2][64]; } HalJpegeRc;
typedef struct {
    void *dev, *regs;
    u32 reg_size, part_x_fill, part_y_fill, sw_bit, part_bytepos, rst_marker_idx;
    RK_U8 *base;
    size_t size;
    JpegeBits bits;
    JpegeSyntax syntax;
    HalJpegeRc hal_rc;
    VepuStrideCfg stride_cfg;
} HalJpegeCtx;
typedef struct {
    MppBuffer input, output;
    void *packet;
    struct { int reg_idx; } flags;
    struct { struct { int quality_target; } info; } *rc_task;
} HalEncTask;
size_t mpp_packet_get_length(void *p) { (void)p; return 0; }
static void jpege_bits_setup(JpegeBits b, void *p, u32 n) { (void)b; (void)p; (void)n; }
static void jpege_seek_bits(JpegeBits b, u32 n) { (void)b; (void)n; }
static void write_jpeg_header(JpegeBits b, JpegeSyntax *s, HalJpegeRc *rc)
{ (void)b; (void)s; (void)rc; }
static int jpege_bits_get_bitpos(JpegeBits b) { (void)b; return 128 * 8; }
static void hal_jpege_rc_update(HalJpegeRc *rc, JpegeSyntax *s) { (void)rc; (void)s; }
static void get_msb_lsb_at_pos(u32 *a, u32 *b, RK_U8 *buf, u32 pos)
{ (void)buf; (void)pos; *a = *b = 0; }
static const u32 qp_reorder_table[64] = {0};
static const u16 jpege_restart_marker[8] = {0};
static void mpp_dev_set_reg_offset(void *dev, u32 index, u32 offset)
{
    struct reg_offset_elem *off = dev;
    for (u32 i = 0; i < 4; i++) if (off[i].index == index) { off[i].offset = offset; return; }
    assert(0);
}
'''
        bridge = r'''
static void pinned_hal_image(u32 *regs, struct reg_offset_elem *off, u32 w, u32 h,
                             u32 fmt, u32 rotation, u32 stride, u32 ver_stride,
                             u32 crop_x, u32 crop_y)
{
    const MppFrameFormat formats[] = {MPP_FMT_YUV420P, MPP_FMT_YUV420SP,
        MPP_FMT_YUV422_YUYV, MPP_FMT_YUV422_UYVY, MPP_FMT_RGB565, MPP_FMT_RGB555,
        MPP_FMT_RGB444, MPP_FMT_ARGB8888, MPP_FMT_RGB101010};
    u32 actual[184]; memset(actual,0xa5,sizeof(actual));
    struct reg_offset_elem actual_off[] = {{48,0},{49,0},{50,0},{77,0}};
    struct HalBuffer in = {.fd=5,.size=input.size}, out = {.fd=6,.size=output.size};
    HalJpegeCtx ctx = {.dev=actual_off,.regs=actual,.reg_size=sizeof(actual),
        .syntax={.width=w,.height=h,.hor_stride=stride*(fmt <= 1 ? 1 : fmt <= 6 ? 2 : 4),
                 .ver_stride=ver_stride,.format=formats[fmt],
                 .rotation=rotation == 1 ? MPP_ENC_ROT_90 : rotation == 2 ? MPP_ENC_ROT_270 : MPP_ENC_ROT_0,
                 .offset_x=crop_x,.offset_y=crop_y}};
    /* Packed HAL offsets use byte strides, unlike its pixel register 61. */
    if (fmt > 1) off[0].offset = crop_y * ctx.syntax.hor_stride + crop_x * (fmt <= 6 ? 2 : 4);
    HalEncTask task = {.input=&in,.output=&out};
    assert(!hal_jpege_vepu2_gen_regs(&ctx,&task));
    assert(!hal_jpege_vepu2_set_extra_info(ctx.dev,&ctx.syntax,0));
    const u32 geometry[] = {48,49,50,60,61,74,103};
    for (u32 i = 0; i < ARRAY_SIZE(geometry); i++) assert(regs[geometry[i]] == actual[geometry[i]]);
    for (u32 i = 0; i < 4; i++) assert(off[i].offset == actual_off[i].offset);
    const u32 unused[] = {56,57,63,64,78,81};
    for (u32 i = 0; i < ARRAY_SIZE(unused); i++) assert(actual[unused[i]] == 0);
    assert(actual[53] == output.size - 128);
    memcpy(regs,actual,sizeof(actual));
    regs[53] = 1000; /* Deliberately smaller capacity for completion boundary tests. */
    memcpy(off,actual_off,sizeof(actual_off));
}
'''
        # The pinned HAL promotes u8 swap_8_in to signed int before << 31.
        # Exempt only its existing shift-base UB, never the JPEG driver checks.
        actual = (stubs + common + '\n__attribute__((no_sanitize("shift-base")))\n' + gen +
                  "\n" + func(hal, "hal_jpege_vepu2_set_extra_info") + bridge)
        source = self.kernel_harness().replace("/* PINNED_HAL_FUNCTIONS */", actual)
        self.compile_run("kernel-pinned-hal", source,
                         (f"-I{cache / 'inc'}", f"-I{cache / 'mpp/common'}",
                          f"-I{cache / 'mpp/hal/vpu/common'}"))

    def test_executed_all_codec_capability_and_registry_matrices(self):
        selection = func(new_hunks(MPP), "mpp_enc_hal_init")
        self.assertIn("HAVE_VEPU2 | HAVE_VEPU2_JPEG", selection)
        self.assertNotIn("TRY_GET_ENC_HAL_API(VPU_CLIENT_VEPU2_JPEG)", selection)
        self.assertNotRegex(selection, r"vcodec_type\s*(?:\|=|=\s*vcodec_type\s*\|)")
        harness = (ROOT / ".github/tests/jpeg_hal_harness.c").read_text()
        self.compile_run("hal-mock", harness.replace("/* PATCHED_HAL_INIT */", selection))

    def test_mpp_both_engines_on_pinned_source_cache(self):
        cache = Path("/tmp/haos-media-packages-9b56348c") / f"mpp-{MPP_COMMIT}"
        source = cache / "mpp/hal/mpp_enc_hal.c"
        init = cache / "mpp/hal/vpu/jpege/hal_jpege_vepu2_v2.c"
        if not source.exists() or not init.exists():
            self.skipTest("optional pinned upstream cache unavailable; offline hunk test still runs")
        for path, digest in ((source, "82eb74ddc0e7ce7e9933afd9225eeba826a13ffaec86378ec66d8394342f2995"),
                             (init, "19e1108fa365c4fe2da99b7dadae17001a0cfdc0a05888fcb3ecdfd9898718f3")):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
        actual_init = func(init.read_text(), "hal_jpege_vepu2_init")
        self.assertIn("HAVE_VEPU2_JPEG", actual_init)
        self.assertIn("VPU_CLIENT_VEPU2_JPEG", actual_init)
        results = []
        for engine in ("git", "patch"):
            work = self.work / f"mpp-cache-{engine}"
            path = work / "mpp/hal/mpp_enc_hal.c"
            path.parent.mkdir(parents=True)
            shutil.copyfile(source, path)
            if engine == "git":
                checked("git", "apply", "--check", "--whitespace=error-all", str(MPP), cwd=work)
                checked("git", "apply", "--whitespace=error-all", str(MPP), cwd=work)
            else:
                result = checked("patch", "--batch", "--forward", "-p1", "-F0", "-i", str(MPP), cwd=work)
                self.assertNotRegex(result.stdout + result.stderr, r"(?i)fuzz|offset")
            results.append(path.read_text())
        self.assertEqual(*results)
        self.assertEqual(func(results[0], "mpp_enc_hal_init"), func(new_hunks(MPP), "mpp_enc_hal_init"))

    def test_mpp_patch_both_engines_on_exact_hunk_preimage(self):
        # Full init context is in the patch; seed the exact original hunk at its
        # original line for deterministic offline engine checks, without network.
        text = MPP.read_text()
        start = int(re.search(r"^@@ -(\d+),", text, re.M)[1])
        lines = []
        active = False
        for line in text.splitlines(True):
            if line.startswith("@@"):
                active = True
            elif active and line[:1] in (" ", "-"):
                lines.append(line[1:])
        before = "\n" * (start - 1) + "".join(lines)
        outputs = []
        for engine in ("git", "patch"):
            work = self.work / f"mpp-{engine}"
            path = work / "mpp/hal/mpp_enc_hal.c"
            path.parent.mkdir(parents=True)
            path.write_text(before)
            if engine == "git":
                checked("git", "apply", "--whitespace=error-all", str(MPP), cwd=work)
            else:
                result = checked("patch", "--batch", "--forward", "-p1", "-F0", "-i",
                                 str(MPP), cwd=work)
                self.assertNotRegex(result.stdout + result.stderr, r"(?i)fuzz|offset")
            outputs.append(path.read_text())
        self.assertEqual(*outputs)


if __name__ == "__main__":
    unittest.main()
