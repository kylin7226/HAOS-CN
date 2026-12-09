/* Deterministic host mocks, NOT a kernel build or concurrent hardware test. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef uint16_t u16;
typedef int spinlock_t;
#define U32_MAX UINT32_MAX
#define BIT(x) (1ul << (x))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define __iomem
#define GFP_KERNEL 0
#define MPP_MAX_MSG_NUM 16
#define MPP_MAX_REG_TRANS_NUM 80
#define MPP_CMD_SET_REG_WRITE 1
#define MPP_CMD_SET_REG_READ 2
#define MPP_CMD_SET_REG_ADDR_OFFSET 3
#define MPP_FLAGS_REG_FD_NO_TRANS 4
#define MPP_FLAGS_REG_NO_OFFSET 64
#define TASK_STATE_ABORT 9
#define DMA_TO_DEVICE 1
#define DMA_FROM_DEVICE 2
#define IRQ_NONE 0
#define IRQ_HANDLED 1
#define IRQ_WAKE_THREAD 2
#define MPP_WORK_TIMEOUT_DELAY 2000
#define DIV_ROUND_UP_ULL(n, d) (((n) + (d) - 1) / (d))
#define spin_lock_irqsave(lock, flags) ((void)(lock), (flags) = 0)
#define spin_unlock_irqrestore(lock, flags) ((void)(lock), (void)(flags))
#define dev_err(...) ((void)0)
#define mpp_err(...) ((void)0)
#define mpp_debug_enter() ((void)0)
#define mpp_debug_leave() ((void)0)
#define mpp_debug(...) ((void)0)
struct mpp_request { u32 cmd, offset, size; void *data; };
struct reg_offset_elem { u32 index, offset; };
struct reg_offset_info { u32 cnt; struct reg_offset_elem elem[MPP_MAX_REG_TRANS_NUM]; };
struct mpp_hw_info { int reg_num, reg_id, reg_start, reg_end, reg_en; };
struct mpp_trans_info { int count; const u16 *table; };
struct mpp_clk_info { void *clk; };
struct mpp_dma_buffer { u64 size; int alive; };
struct mpp_mem_region { u64 iova, len; u32 reg_idx, fd; struct mpp_dma_buffer *hdl; };
struct mpp_dev_var { struct mpp_hw_info *hw_info; };
struct mpp_taskqueue { spinlock_t running_lock; unsigned long core_idle; };
struct mpp_service { u32 timing_en; };
struct mpp_session { struct mpp_dev *mpp; u32 msg_flags, trans_count; const u16 *trans_table; };
struct mpp_task {
    struct mpp_session *session;
    struct mpp_dev *mpp;
    int core_id;
    unsigned long state;
    u32 irq_status;
    struct mpp_hw_info *hw_info;
    u32 *reg;
    u32 mem_count;
    struct mpp_mem_region mem_regions[80];
};
struct mpp_dev {
    int core_id, disable, reset_request;
    u32 irq_status;
    struct mpp_task *cur_task;
    struct mpp_taskqueue *queue;
    struct mpp_service *srv;
    struct mpp_dev_var *var;
    void *iommu_info;
};
struct mpp_task_msgs { u32 req_cnt; struct mpp_request reqs[MPP_MAX_MSG_NUM]; };
static void set_bit(int bit, unsigned long *p) { *p |= BIT(bit); }
static void clear_bit(int bit, unsigned long *p) { *p &= ~BIT(bit); }
static int test_bit(int bit, const unsigned long *p) { return !!(*p & BIT(bit)); }
static void atomic_inc(int *p) { (*p)++; }
static int copy_fail, copies, frees, finishes, release_on_finish, syncs;
static u32 hw[1024], hw_irq;
static char trace[4096];
static unsigned trace_len;
static void event(char c) { assert(trace_len + 1 < sizeof(trace)); trace[trace_len++] = c; }
static int copy_from_user(void *dst, const void *src, size_t n)
{ copies++; if (copy_fail) return 1; memcpy(dst, src, n); return 0; }
static int copy_to_user(void *dst, const void *src, size_t n)
{ return copy_from_user(dst, src, n); }
static void *kzalloc(size_t n, int flags) { (void)flags; return calloc(1,n); }
static void kfree(void *p) { frees++; free(p); }
static void mpp_task_init(struct mpp_session *s, struct mpp_task *t) { t->session = s; }
static void mpp_task_finalize(struct mpp_session *s, struct mpp_task *t)
{ (void)s; for (u32 i = 0; i < t->mem_count; i++) t->mem_regions[i].hdl->alive = 0; }
static struct mpp_dma_buffer input, output, u_plane, v_plane;
static struct mpp_dma_buffer *buffers[16];
static u64 iovas[16];
static int import_fail;
static int mpp_translate_reg_address(struct mpp_session *s, struct mpp_task *t,
                                     int fmt, u32 *reg, u32 count,
                                     struct reg_offset_info *off)
{
    (void)fmt; (void)off;
    if (import_fail) return -EINVAL;
    const u16 indices[] = {48,49,50,56,57,63,64,77,78,81};
    const u16 *table = s->trans_count ? s->trans_table : indices;
    unsigned n = s->trans_count ? s->trans_count : ARRAY_SIZE(indices);
    for (unsigned j = 0; j < n; j++) {
        unsigned i = table[j];
        if (i >= count) return -EINVAL;
        u32 fd = s->msg_flags & MPP_FLAGS_REG_NO_OFFSET ? reg[i] : reg[i] & 0x3ff;
        if (!fd) continue;
        if (fd >= ARRAY_SIZE(buffers) || !buffers[fd]) return -EINVAL;
        u32 offset = s->msg_flags & MPP_FLAGS_REG_NO_OFFSET ? 0 : reg[i] >> 10;
        assert(t->mem_count < ARRAY_SIZE(t->mem_regions));
        struct mpp_mem_region *m = &t->mem_regions[t->mem_count++];
        m->iova = iovas[fd];
        m->hdl = buffers[fd];
        m->len = m->hdl->size;
        m->hdl->alive = 1;
        m->reg_idx = i;
        m->fd = fd;
        reg[i] = m->iova + offset;
    }
    return 0;
}
static void mpp_dma_buf_sync(struct mpp_dma_buffer *b, u32 off, u32 n, int dir, bool cpu)
{
    (void)dir; (void)cpu;
    assert(b && b->alive && (u64)off + n <= b->size);
    syncs++; event('D');
}
static void writel_relaxed(u32 v, void *p) { *(u32 *)p = v; event('C'); }
static void mpp_write_relaxed(struct mpp_dev *m, u32 off, u32 v)
{ (void)m; hw[off/4] = v; event('F'); }
static void mpp_write(struct mpp_dev *m, u32 off, u32 v)
{ (void)m; hw[off/4] = v; event(off == 0x19c ? 'S' : 'I'); }
static u32 mpp_read(struct mpp_dev *m, u32 off)
{ (void)m; return off == 0x1b4 ? hw_irq : hw[off/4]; }
static void mpp_write_req(struct mpp_dev *m, u32 *r, u32 s, u32 e, u32 en)
{ (void)m; for (u32 i = s; i < e; i++) { assert(i < 184); if (i != en) hw[i] = r[i]; } event('W'); }
static void mpp_read_req(struct mpp_dev *m, u32 *r, u32 s, u32 e)
{ (void)m; for (u32 i = s; i < e; i++) { assert(i < 184); r[i] = hw[i]; } }
static void mpp_iommu_flush_tlb(void *p) { (void)p; event('T'); }
static void mpp_task_run_begin(struct mpp_task *t, u32 en, u32 delay)
{ (void)t; (void)en; (void)delay; event('B'); }
static void mpp_task_run_end(struct mpp_task *t, u32 en) { (void)t; (void)en; event('E'); }
static void wmb(void) { event('M'); }
static void mpp_time_diff(struct mpp_task *t) { (void)t; }
struct reset_control;
static int reset_calls, reset_fail_call;
static void udelay(unsigned us) { (void)us; }
static int mpp_safe_reset(struct reset_control *r)
{ (void)r; return ++reset_calls == reset_fail_call ? -EIO : 0; }
static int mpp_safe_unreset(struct reset_control *r) { return mpp_safe_reset(r); }
static int mpp_task_finish(struct mpp_session *, struct mpp_task *);

/* DRIVER_TYPES_AND_FUNCTIONS */
/* PINNED_HAL_FUNCTIONS */

static int mpp_task_finish(struct mpp_session *s, struct mpp_task *t)
{
    finishes++;
    int ret = vepu_jpeg_finish(s->mpp, t);
    if (release_on_finish) vepu_jpeg_free_task(s, t);
    return ret;
}
static void rejected(struct mpp_session *s, struct mpp_task_msgs *msgs)
{
    trace_len = 0;
    assert(!vepu_jpeg_alloc_task(s,msgs));
    assert(trace_len == 0);
}
static void accepted(struct mpp_session *s, struct mpp_task_msgs *msgs)
{
    struct mpp_task *mt = vepu_jpeg_alloc_task(s,msgs);
    assert(mt);
    vepu_jpeg_free_task(s,mt);
}
static void image(u32 *regs, struct reg_offset_elem *off, u32 w, u32 h,
                  u32 fmt, u32 rotation, u32 stride, u32 ver_stride,
                  u32 crop_x, u32 crop_y)
{
    u32 ew = rotation ? h : w, eh = rotation ? w : h;
    u32 bpp = fmt <= 1 ? 1 : fmt <= 6 ? 2 : 4;
    memset(regs,0,184 * sizeof(*regs));
    regs[48] = regs[49] = regs[50] = 5;
    regs[77] = 6; regs[53] = 1000;
    regs[60] = ((((ew + 15) & ~15u) - ew) / 4) << 4 |
                (((eh + 15) & ~15u) - eh);
    regs[61] = stride;
    regs[74] = fmt << 4 | rotation << 2;
    regs[103] = ((ew + 15) / 16) << 8 | ((eh + 15) / 16) << 20 | 2 << 4 | 1 << 6 | 1;
    off[0] = (struct reg_offset_elem){48, crop_y * stride * bpp + crop_x * bpp};
    off[1] = (struct reg_offset_elem){49, 0};
    off[2] = (struct reg_offset_elem){50, 0};
    off[3] = (struct reg_offset_elem){77, 128};
    if (fmt <= 1) {
        off[1].offset = stride * ver_stride + crop_y / 2 * (fmt ? stride : stride / 2) +
                        (fmt ? crop_x : crop_x / 2);
        off[2].offset = fmt ? (crop_x || crop_y ? 0 : off[1].offset) :
                        stride * ver_stride * 5 / 4 + crop_y / 2 * (stride / 2) + crop_x / 2;
    }
    input.size = fmt <= 1 ? (u64)stride * ver_stride * 3 / 2 : (u64)stride * ver_stride * bpp;
    output.size = 4096;
    buffers[5] = &input; buffers[6] = &output;
    buffers[7] = &u_plane; buffers[8] = &v_plane;
    for (u32 i = 0; i < ARRAY_SIZE(iovas); i++) iovas[i] = 0x10000 + i * 0x1000000;
#ifdef TEST_PINNED_HAL
    pinned_hal_image(regs,off,w,h,fmt,rotation,stride,ver_stride,crop_x,crop_y);
#endif
}
static void requests(struct mpp_task_msgs *msgs, u32 *regs, struct reg_offset_elem *off)
{
    memset(msgs,0,sizeof(*msgs));
    msgs->req_cnt = 2;
    msgs->reqs[0] = (struct mpp_request){1,0,184 * sizeof(u32),regs};
    msgs->reqs[1] = (struct mpp_request){3,0,4 * sizeof(*off),off};
}
int main(void)
{
    struct mpp_request req = {0};
    for (u32 off = 0; off <= 760; off++)
        for (u32 size = 0; size <= 760; size++) {
            req.offset = off; req.size = size;
            bool valid = !(off & 3) && !(size & 3) && off <= 736 && size <= 736-off;
            assert((vepu_jpeg_check_req(&req) == 0) == valid);
        }
    req.offset = 0xfffffffcu; req.size = 8; assert(vepu_jpeg_check_req(&req));
    req.offset = 0; req.size = UINT32_MAX; assert(vepu_jpeg_check_req(&req));
    assert(!vepu_jpeg_dma_extent(0x10000,4096,128,3968));
    assert(vepu_jpeg_dma_extent(0,4096,4096,0));
    assert(vepu_jpeg_dma_extent(0,4096,128,3969));
    assert(vepu_jpeg_dma_extent(UINT32_MAX,4096,1,1));
    assert(!vepu_jpeg_dma_extent(UINT32_MAX,4096,0,1));
    assert(vepu_jpeg_dma_extent(UINT32_MAX,4096,0,2));
    assert(vepu_jpeg_dma_extent(0,UINT64_MAX,0,1));
    assert(vepu_jpeg_dma_extent(UINT64_MAX,4096,UINT64_MAX,UINT64_MAX));
    struct mpp_taskqueue q = {.core_idle = 1};
    struct mpp_service srv = {0};
    struct mpp_dev_var var = {.hw_info = &vepu_jpeg_hw_info};
    struct vepu_jpeg_dev enc = {.mpp = {.queue=&q,.srv=&srv,.var=&var}};
    u32 cache;
    enc.cache_clear = &cache;
    struct mpp_dev *m = &enc.mpp;
    struct mpp_session session = {.mpp=m,.msg_flags=MPP_FLAGS_REG_NO_OFFSET};
    u32 regs[184];
    struct reg_offset_elem offsets[5];
    struct mpp_task_msgs msgs;
    image(regs,offsets,640,480,1,0,640,480,0,0); requests(&msgs,regs,offsets);
    struct vepu_jpeg_task task = {0};
    assert(!vepu_jpeg_extract(&task,&msgs) && task.w_req_cnt == 1);
    assert(vepu_jpeg_extract(&task,&msgs));
    msgs.req_cnt = 17; rejected(&session,&msgs);
    requests(&msgs,regs,offsets);
    const u32 partial[] = {53,77,103,183};
    for (u32 i = 0; i < ARRAY_SIZE(partial); i++) {
        msgs.reqs[0] = (struct mpp_request){1,partial[i]*4,4,&regs[partial[i]]};
        copies = 0; rejected(&session,&msgs); assert(!copies);
    }
    msgs.reqs[0] = (struct mpp_request){1,0,0,NULL}; rejected(&session,&msgs);
    requests(&msgs,regs,offsets);
    msgs.req_cnt = 3; msgs.reqs[2] = msgs.reqs[0]; rejected(&session,&msgs);
    msgs.reqs[2] = (struct mpp_request){1,53*4,4,&regs[53]}; rejected(&session,&msgs);
    requests(&msgs,regs,offsets);
    copy_fail = 1; rejected(&session,&msgs); copy_fail = 0;
    offsets[4] = (struct reg_offset_elem){184,1}; msgs.reqs[1].size = 5*sizeof(*offsets);
    rejected(&session,&msgs); msgs.reqs[1].size = 9; rejected(&session,&msgs);
    requests(&msgs,regs,offsets);
    msgs.req_cnt = 16;
    for (u32 i = 2; i < 16; i++) msgs.reqs[i] = (struct mpp_request){2,732,4,&regs[183]};
    accepted(&session,&msgs);
    msgs.reqs[2] = (struct mpp_request){2,1,0,NULL}; rejected(&session,&msgs);
    msgs.reqs[2] = (struct mpp_request){99,0,0,NULL}; rejected(&session,&msgs);
    requests(&msgs,regs,offsets);
    const u32 resolutions[][2] = {{640,480},{1920,1080},{2560,1440},{3840,2160}};
    for (u32 i = 0; i < ARRAY_SIZE(resolutions); i++)
        for (u32 fmt = 0; fmt <= 8; fmt++)
            for (u32 rot = 0; rot <= 2; rot++) {
                u32 w = resolutions[i][0], h = resolutions[i][1];
                image(regs,offsets,w,h,fmt,rot,w,h,0,0);
                u64 sizes[3]; u32 active;
                assert(!vepu_jpeg_input_extents(regs,sizes,&active));
                assert(sizes[0] == (u64)w*h*(fmt <= 1 ? 1 : fmt <= 6 ? 2 : 4));
                accepted(&session,&msgs);
            }
    image(regs,offsets,640,480,1,0,640,480,0,0);
    offsets[1].offset = offsets[2].offset = 0;
    input.size = 4096; rejected(&session,&msgs);
    image(regs,offsets,640,480,1,0,640,480,0,0); accepted(&session,&msgs);
    for (u32 idx = 48; idx <= 49; idx++) {
        u32 save = regs[idx]; regs[idx] = 0;
        hw[idx] = 0xdead0000; rejected(&session,&msgs); assert(hw[idx] == 0xdead0000);
        regs[idx] = save;
    }
    regs[49] = regs[50] = 0;
    offsets[1].offset = offsets[2].offset = 0; rejected(&session,&msgs);
    image(regs,offsets,640,480,0,0,640,480,0,0);
    regs[50] = 0; offsets[2].offset = 0; rejected(&session,&msgs);
    regs[50] = 8; regs[49] = 7;
    offsets[1].offset = offsets[2].offset = 0;
    u_plane.size = v_plane.size = 320*240; accepted(&session,&msgs);
    v_plane.size--; rejected(&session,&msgs); v_plane.size++;
    u_plane.size--; rejected(&session,&msgs); u_plane.size++;
    image(regs,offsets,640,480,1,0,640,480,0,0);
    regs[48] = 7; regs[49] = regs[50] = 8;
    offsets[1].offset = offsets[2].offset = 0;
    u_plane.size = 640*480; v_plane.size = 640*240;
    accepted(&session,&msgs);
    u_plane.size = 4096; rejected(&session,&msgs); u_plane.size = 640*480;
    u_plane.size--; rejected(&session,&msgs); u_plane.size++;
    v_plane.size--; rejected(&session,&msgs); v_plane.size++;
    offsets[0].offset = 1; rejected(&session,&msgs); offsets[0].offset = 0;
    offsets[1].offset = 1; rejected(&session,&msgs); offsets[1].offset = 0;
    offsets[2].offset = 1; rejected(&session,&msgs); offsets[2].offset = 0;
    image(regs,offsets,640,480,2,0,640,480,0,0);
    regs[49] = 7; u_plane.size = 4096; rejected(&session,&msgs);
    u_plane.size = input.size; accepted(&session,&msgs);
    regs[49] = regs[50] = 0; accepted(&session,&msgs);
    memset(hw,0xa5,sizeof(hw));
    struct mpp_task *mt = vepu_jpeg_alloc_task(&session,&msgs); assert(mt);
    trace_len = 0; assert(!vepu_jpeg_run(m,mt));
    assert(hw[49] == 0 && hw[50] == 0);
    for (u32 i = 0; i < 184; i++)
        assert(hw[i] == (i == 103 ? to_jpeg_task(mt)->reg[i] | 1 : to_jpeg_task(mt)->reg[i]));
    vepu_jpeg_free_task(&session,mt);
    image(regs,offsets,320,240,1,0,640,480,16,16); accepted(&session,&msgs);
    image(regs,offsets,320,240,0,0,640,480,16,16); accepted(&session,&msgs);
    image(regs,offsets,320,240,1,0,640,480,320,240); rejected(&session,&msgs);
    input.size += 320; accepted(&session,&msgs);
    image(regs,offsets,628,478,1,0,632,480,0,0); accepted(&session,&msgs);
    image(regs,offsets,8192,32,1,0,8192,32,0,0); accepted(&session,&msgs);
    image(regs,offsets,16,65520,1,0,16,65520,0,0); accepted(&session,&msgs);
    for (u32 rot = 1; rot <= 2; rot++) {
        image(regs,offsets,320,240,1,rot,640,480,16,16); accepted(&session,&msgs);
    }
    image(regs,offsets,640,480,1,0,640,480,0,0);
    for (u32 fmt = 9; fmt <= 15; fmt++) {
        regs[74] = fmt << 4; rejected(&session,&msgs);
    }
    regs[74] = 1 << 4 | 3 << 2; rejected(&session,&msgs); regs[74] = 1 << 4;
    const u32 bad_strides[] = {0,632,639,1<<15,UINT32_MAX};
    for (u32 i = 0; i < ARRAY_SIZE(bad_strides); i++) {
        regs[61] = bad_strides[i]; rejected(&session,&msgs);
    }
    regs[61] = 640;
    u32 enable = regs[103];
    regs[103] &= ~(0xfffu<<8); rejected(&session,&msgs); regs[103] = enable;
    regs[103] &= ~(0xfffu<<20); rejected(&session,&msgs); regs[103] = enable;
    regs[103] = 3<<4; rejected(&session,&msgs); regs[103] = enable;
    const u32 unused[] = {56,57,63,64,78,81};
    for (u32 i = 0; i < ARRAY_SIZE(unused); i++) {
        regs[unused[i]] = 5; rejected(&session,&msgs); regs[unused[i]] = 0;
        offsets[4] = (struct reg_offset_elem){unused[i],128};
        msgs.reqs[1].size = 5*sizeof(*offsets); rejected(&session,&msgs);
        msgs.reqs[1].size = 4*sizeof(*offsets);
    }
    const u16 omit_y[] = {49,50,77}, omit_uv[] = {48,50,77}, omit_v[] = {48,49,77};
    session.trans_count = 3; session.trans_table = omit_y; rejected(&session,&msgs);
    session.trans_table = omit_uv; rejected(&session,&msgs);
    session.trans_table = omit_v; rejected(&session,&msgs);
    const u16 complete[] = {48,49,50,77}; session.trans_count = 4; session.trans_table = complete;
    accepted(&session,&msgs); session.trans_count = 0;
    session.msg_flags |= MPP_FLAGS_REG_FD_NO_TRANS; rejected(&session,&msgs);
    session.msg_flags = 0;
    accepted(&session,&msgs);
    regs[48] = 5 | (1<<10); accepted(&session,&msgs);
    regs[49] = 5 | (1<<10); rejected(&session,&msgs); regs[49] = 5; regs[48] = 5;
    regs[48] = 1<<10; rejected(&session,&msgs); regs[48] = 5;
    session.msg_flags = MPP_FLAGS_REG_NO_OFFSET;
    offsets[3].offset = 4096; rejected(&session,&msgs);
    offsets[3].offset = UINT32_MAX; rejected(&session,&msgs); offsets[3].offset = 128;
    offsets[0].offset = UINT32_MAX; rejected(&session,&msgs); offsets[0].offset = 0;
    offsets[4] = (struct reg_offset_elem){48,UINT32_MAX};
    offsets[0].offset = UINT32_MAX; msgs.reqs[1].size = 5*sizeof(*offsets);
    rejected(&session,&msgs); offsets[0].offset = 0; msgs.reqs[1].size = 4*sizeof(*offsets);
    iovas[5] = UINT32_MAX - 640*480 + 1; rejected(&session,&msgs);
    iovas[5] = (u64)UINT32_MAX + 1; rejected(&session,&msgs);
    image(regs,offsets,640,480,1,0,640,480,0,0);
    input.size = UINT64_MAX; rejected(&session,&msgs);
    image(regs,offsets,32752,65520,7,0,32752,65520,0,0);
    assert(input.size > UINT32_MAX); rejected(&session,&msgs);
    image(regs,offsets,640,480,1,0,640,480,0,0);
    import_fail = 1; rejected(&session,&msgs); import_fail = 0;
    offsets[4] = (struct reg_offset_elem){103,16}; msgs.reqs[1].size = 5*sizeof(*offsets);
    rejected(&session,&msgs); offsets[4] = (struct reg_offset_elem){53,4096};
    rejected(&session,&msgs); msgs.reqs[1].size = 4*sizeof(*offsets);
    frees = finishes = 0;
    mt = vepu_jpeg_alloc_task(&session,&msgs);
    assert(mt && to_jpeg_task(mt)->offset_bs == 128);
    assert(vepu_jpeg_prepare(m,mt) == mt && !(q.core_idle & 1));
    struct mpp_task next = {0};
    assert(!vepu_jpeg_prepare(m,&next));
    set_bit(m->core_id,&q.core_idle); assert(vepu_jpeg_prepare(m,mt) == mt);
    m->cur_task = mt; trace_len = 0;
    assert(!vepu_jpeg_run(m,mt) && cache == 1);
    trace[trace_len] = 0; assert(strstr(trace,"TBMSE"));
    hw_irq = 0; assert(vepu_jpeg_irq(m) == IRQ_NONE);
    hw_irq = 1 | 4; assert(vepu_jpeg_irq(m) == IRQ_HANDLED && m->cur_task == mt);
    hw_irq = 3; assert(vepu_jpeg_irq(m) == IRQ_WAKE_THREAD);
    hw[53] = 8000; release_on_finish = 1;
    assert(vepu_jpeg_isr(m) == IRQ_HANDLED && !m->cur_task && (q.core_idle & 1));
    assert(finishes == 1 && frees == 1);
    assert(vepu_jpeg_isr(m) == IRQ_HANDLED && finishes == 1);
    mt = vepu_jpeg_alloc_task(&session,&msgs); assert(mt);
    m->cur_task = mt; m->irq_status = 0;
    assert(vepu_jpeg_isr(m) == IRQ_HANDLED && m->reset_request == 1 && frees == 2);
    mt = vepu_jpeg_alloc_task(&session,&msgs); assert(mt);
    u32 result = 0;
    struct vepu_jpeg_task *jpeg = to_jpeg_task(mt);
    jpeg->r_req_cnt = 1; jpeg->r_reqs[0] = (struct mpp_request){2,732,4,&result};
    jpeg->reg[183] = 0x12345678;
    assert(!vepu_jpeg_result(m,mt,&msgs) && result == 0x12345678);
    copy_fail = 1; assert(vepu_jpeg_result(m,mt,&msgs) == -EFAULT); copy_fail = 0;
    jpeg->r_reqs[0].size = 8; assert(vepu_jpeg_result(m,mt,&msgs) == -EINVAL);
    jpeg->r_req_cnt = 0;
    hw[53] = 1; assert(!vepu_jpeg_finish(m,mt));
    hw[53] = 8001; assert(vepu_jpeg_finish(m,mt) == -EIO);
    vepu_jpeg_free_task(&session,mt);
    mt = vepu_jpeg_alloc_task(&session,&msgs); assert(mt);
    m->cur_task = mt; hw_irq = 1 | 16;
    assert(vepu_jpeg_irq(m) == IRQ_WAKE_THREAD);
    assert(vepu_jpeg_isr(m) == IRQ_HANDLED && m->reset_request == 2);
    mt = vepu_jpeg_alloc_task(&session,&msgs); assert(mt);
    m->cur_task = mt; m->irq_status = 3; set_bit(TASK_STATE_ABORT,&mt->state);
    assert(vepu_jpeg_isr(m) == IRQ_HANDLED && m->reset_request == 3);
    for (int fail = 1; fail <= 4; fail++) {
        reset_calls = 0; reset_fail_call = fail;
        assert(vepu_jpeg_reset(m) == -EIO && reset_calls == 4 && enc.reset_error == -EIO);
        trace_len = 0; assert(vepu_jpeg_run(m,&next) == -EIO && trace_len == 0);
    }
    reset_calls = reset_fail_call = 0;
    assert(!vepu_jpeg_reset(m) && reset_calls == 4 && !enc.reset_error);
    assert(syncs > 0);
    return 0;
}
