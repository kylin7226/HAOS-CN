/* Single-threaded mocks cannot simulate DMA or IRQ quiescence. */
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <limits.h>
#include <stdarg.h>

typedef uint64_t u64;
typedef int64_t s64;
typedef uint64_t phys_addr_t;
typedef struct { s64 value; } atomic64_t;
#define ATOMIC64_INIT(v) {v}
#define U32_MAX UINT32_MAX
#define SZ_64M (64UL * 1024 * 1024)
#define SZ_128M (2 * SZ_64M)
#define SZ_256M (4 * SZ_64M)
#define PAGE_SIZE 4096UL
#define PAGE_SHIFT 12
#define DIV_ROUND_UP(n, d) (((n) + (d) - 1) / (d))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define GFP_KERNEL 0
#define GFP_DMA32 1
#define __GFP_NOWARN 2
#define __GFP_NORETRY 4
#define VM_MAP 0
#define PAGE_KERNEL 0
#define ERR_PTR(e) ((void *)(intptr_t)(e))
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define check_add_overflow(a, b, out) __builtin_add_overflow(a, b, out)
#define u64_to_user_ptr(p) ((void *)(uintptr_t)(p))
static s64 atomic64_read(atomic64_t *a) { return a->value; }
static void atomic64_inc(atomic64_t *a) { a->value++; }
static void atomic64_dec(atomic64_t *a) { a->value--; }
static void atomic64_add(s64 n, atomic64_t *a) { a->value += n; }
static void atomic64_sub(s64 n, atomic64_t *a) { a->value -= n; }
static s64 atomic64_cmpxchg(atomic64_t *a, s64 old, s64 value)
{ s64 was = a->value; if (was == old) a->value = value; return was; }
static bool atomic64_try_cmpxchg(atomic64_t *a, s64 *old, s64 value)
{ if (a->value != *old) { *old = a->value; return false; } a->value = value; return true; }
struct list_head { struct list_head *next, *prev; };
#define INIT_LIST_HEAD(l) ((l)->next = (l), (l)->prev = (l))
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define list_for_each_entry(pos, head, member) \
    for (struct list_head *_node = (head)->next; \
         _node != (head) && ((pos) = container_of(_node, __typeof__(*(pos)), member), 1); \
         _node = _node->next)
static bool list_empty(struct list_head *l) { return l->next == l; }
static void list_add_tail(struct list_head *n, struct list_head *l)
{ n->next = l; n->prev = l->prev; l->prev->next = n; l->prev = n; }
static void list_del_init(struct list_head *n)
{ n->prev->next = n->next; n->next->prev = n->prev; INIT_LIST_HEAD(n); }
enum dma_data_direction { DMA_BIDIRECTIONAL, DMA_TO_DEVICE, DMA_FROM_DEVICE };
enum { RGA_MMU, RGA_IOMMU };
enum { RGA_DMA_BUFFER, RGA_DMA_BUFFER_PTR, RGA_VIRTUAL_ADDRESS };
enum { RGA_MEM_UNDER_4G = 1, RGA_MEM_PHYSICAL_CONTIGUOUS = 2 };
enum { RGA_JOB_STATE_FINISH, RGA_JOB_STATE_INTR_ERR };
static bool test_bit(unsigned n, unsigned long *s) { return (*s & (1UL << n)) != 0; }
struct page { phys_addr_t phys; };
struct scatterlist { struct page *page; phys_addr_t phys, dma; size_t length; bool bus; };
struct sg_table { struct scatterlist *sgl; unsigned orig_nents, nents; };
#define for_each_sg(sgl, sg, count, i) \
    for ((i) = 0, (sg) = (sgl); (i) < (int)(count); (i)++, (sg)++)
#define sg_page(sg) ((sg)->page)
#define sg_phys(sg) ((sg)->phys)
#define sg_dma_is_bus_address(sg) ((sg)->bus)
struct device { int id; };
struct dma_buf { size_t size; int refs; unsigned char *data; struct sg_table *sgt; };
struct dma_buf_attachment { struct dma_buf *origin; struct device *dev; };
struct rga_dma_buffer {
    struct dma_buf *dma_buf; struct dma_buf_attachment *attach; struct sg_table *sgt;
    struct device *map_dev; enum dma_data_direction dir; size_t size, offset;
    u64 dma_addr, iova;
};
struct rga_hw_data { int mmu; };
struct rga_iommu { struct device *default_dev; };
struct rga_scheduler_t { struct rga_hw_data *data; struct rga_iommu *iommu_info;
                         struct device *dev; int core; };
struct rga_session { atomic64_t rga2_stage_active_bytes; };
struct rga_job { struct rga_scheduler_t *scheduler; struct rga_session *session;
                 struct list_head rga2_stage_list; int ret, finished_count, task_count;
                 unsigned long state; };
struct rga_memory_parm { int size, width, height, format; };
struct rga_external_buffer { int type; u64 memory; struct rga_memory_parm memory_parm; };
struct rga_virt_addr { struct page **pages; unsigned page_count; };
struct rga_internal_buffer { struct rga_dma_buffer *dma_buffer; unsigned mm_flag;
    phys_addr_t phys_addr; size_t size; struct rga_scheduler_t *scheduler;
    bool rga2_dma_incompatible; int type; struct rga_virt_addr *virt_addr; };
struct rga_rga2_stage;
struct rga_job_buffer { struct rga_dma_buffer *rga2_bounce[3];
    struct rga_internal_buffer *rga2_bounce_origin[3]; int rga2_bounce_count;
    struct rga_rga2_stage *rga2_stage[3]; int rga2_stage_count; };
struct { struct rga_scheduler_t *scheduler[2]; unsigned map_scheduler_index; } driver;
#define rga_drvdata (&driver)
static struct device dev2 = {2}, dev3 = {3};
static struct rga_hw_data hw2 = {RGA_MMU}, hw3 = {RGA_IOMMU};
static struct rga_iommu iommu = {&dev3};
static struct rga_scheduler_t core2 = {&hw2, NULL, &dev2, 2};
static struct rga_scheduler_t core3 = {&hw3, &iommu, &dev3, 3};
static struct dma_buf origin;
static int attachments, maps[4], unmapped[4], errors, eio_errors;
static int cpu_access_error, stage_map_error, stage_maps, stage_unmaps, fail_page;
static int direct_error, probe_error, fallback_error, attach_error;
static void log_error(const char *fmt, ...)
{
    errors++;
    if (strstr(fmt, "Failed to map attachment")) {
        va_list args; va_start(args, fmt);
        if (va_arg(args, int) == -EIO) eio_errors++;
        va_end(args);
    }
}
#define rga_err(...) log_error(__VA_ARGS__)
#define rga_job_err(job, ...) ((void)(job), log_error(__VA_ARGS__))
static void get_dma_buf(struct dma_buf *b) { assert(b); b->refs++; }
static void dma_buf_put(struct dma_buf *b) { assert(b && b->refs > 0); b->refs--; }
static struct dma_buf *dma_buf_get(int fd)
{ if (fd != 7) return ERR_PTR(-EBADF); get_dma_buf(&origin); return &origin; }
static struct dma_buf_attachment *dma_buf_attach(struct dma_buf *b, struct device *dev)
{
    if (attach_error) return ERR_PTR(attach_error);
    struct dma_buf_attachment *a = malloc(sizeof(*a)); assert(a);
    *a = (struct dma_buf_attachment){b, dev}; attachments++; return a;
}
static struct sg_table *dma_buf_map_attachment_unlocked(struct dma_buf_attachment *a,
                                                        enum dma_data_direction dir)
{
    assert(dir == DMA_BIDIRECTIONAL); maps[a->dev->id]++;
    int e = a->dev == &dev2 ? direct_error : (maps[3] == 1 ? probe_error : fallback_error);
    return e ? ERR_PTR(e) : a->origin->sgt;
}
static void dma_buf_unmap_attachment_unlocked(struct dma_buf_attachment *a,
                                              struct sg_table *sgt, enum dma_data_direction dir)
{ assert(sgt == a->origin->sgt && dir == DMA_BIDIRECTIONAL); unmapped[a->dev->id]++; }
static void dma_buf_detach(struct dma_buf *b, struct dma_buf_attachment *a)
{ assert(a->origin == b); attachments--; free(a); }
/* The DMA address is deliberately unrelated to SG physical ranges. */
static int rga_dma_set_buffer_mapping(struct sg_table *sgt, struct rga_dma_buffer *b,
    enum dma_data_direction dir, struct device *dev, const char *source, bool pages)
{
    assert(source); (void)pages; b->sgt = sgt; b->map_dev = dev; b->dir = dir;
    b->size = origin.size; b->dma_addr = 0x8000; return 0;
}
static int rga_image_size_cal(int w, int h, int f, void *a, void *b, void *c)
{ (void)w; (void)h; (void)f; (void)a; (void)b; (void)c; return 4096; }
static void rga_dump_memory_parm(struct rga_memory_parm *p) { (void)p; }
static const char *rga_get_memory_type_str(int t) { (void)t; return "mock"; }
static bool rga_mm_check_memory_limit(struct rga_scheduler_t *s, unsigned flags)
{ (void)s; (void)flags; return true; }
static void *kzalloc(size_t n, int flags) { (void)flags; return calloc(1, n); }
static void *kvcalloc(size_t n, size_t s, int flags) { (void)flags; return calloc(n, s); }
#define kfree free
#define kvfree free
static struct page *alloc_page(int flags)
{ assert(flags & GFP_DMA32); return fail_page ? NULL : calloc(1, sizeof(struct page)); }
#define __free_page free
static void *vmap(struct page **p, unsigned n, int flags, int prot)
{ (void)flags; (void)prot; assert(p && n); return calloc(n, PAGE_SIZE); }
#define vunmap free
static struct sg_table *rga_alloc_sgt_segment(struct page **p, unsigned n, size_t off,
                                             size_t size, size_t segment, int flags)
{
    (void)off; (void)flags; assert(p && n && segment == PAGE_SIZE);
    struct sg_table *sgt = calloc(1, sizeof(*sgt)); assert(sgt);
    sgt->sgl = calloc(n, sizeof(*sgt->sgl)); assert(sgt->sgl);
    sgt->orig_nents = sgt->nents = n;
    for (unsigned i = 0; i < n; i++) {
        size_t len = size < PAGE_SIZE ? size : PAGE_SIZE; size -= len;
        sgt->sgl[i] = (struct scatterlist){p[i], (i + 1) * PAGE_SIZE, (i + 1) * PAGE_SIZE, len, false};
    }
    assert(size == 0); return sgt;
}
static void rga_free_sgt(struct sg_table **p) { free((*p)->sgl); free(*p); *p = NULL; }
static int rga_dma_map_sgt_pages(struct sg_table *sgt, struct rga_dma_buffer *b,
                                enum dma_data_direction dir, struct device *dev)
{
    assert(dev == &dev2 && dir == DMA_BIDIRECTIONAL);
    if (stage_map_error) return stage_map_error;
    b->sgt = sgt; b->map_dev = dev; b->dir = dir; stage_maps++; return 0;
}
static void rga_dma_unmap_sgt(struct rga_dma_buffer *b)
{ assert(b->map_dev == &dev2); stage_unmaps++; }
static size_t rga_dma_max_segment_size(struct device *d) { (void)d; return PAGE_SIZE; }
static bool rga_mm_buffer_uses_dma_address(struct rga_job *j, struct rga_internal_buffer *b)
{ return b->dma_buffer && b->dma_buffer->map_dev == j->scheduler->dev; }
static struct sg_table *rga_mm_lookup_sgt(struct rga_internal_buffer *b) { return b->dma_buffer->sgt; }
struct iosys_map { void *vaddr; };
#define IOSYS_MAP_INIT_VADDR(v) {v}
static int dma_buf_begin_cpu_access(struct dma_buf *b, enum dma_data_direction d)
{ (void)b; assert(d == DMA_BIDIRECTIONAL); return cpu_access_error; }
static int dma_buf_end_cpu_access(struct dma_buf *b, enum dma_data_direction d)
{ (void)b; assert(d == DMA_BIDIRECTIONAL); return 0; }
static int dma_buf_vmap_unlocked(struct dma_buf *b, struct iosys_map *m) { m->vaddr = b->data; return 0; }
static void dma_buf_vunmap_unlocked(struct dma_buf *b, struct iosys_map *m) { (void)b; (void)m; }
static void iosys_map_memcpy_from(void *v, struct iosys_map *m, size_t off, size_t n)
{ memcpy(v, (char *)m->vaddr + off, n); }
static void iosys_map_memcpy_to(struct iosys_map *m, size_t off, void *v, size_t n)
{ memcpy((char *)m->vaddr + off, v, n); }
static void dma_sync_sg_for_device(struct device *d, struct scatterlist *s, unsigned n,
                                   enum dma_data_direction dir)
{ (void)d; (void)s; (void)n; (void)dir; }
#define dma_sync_sg_for_cpu dma_sync_sg_for_device

/* DRIVER_FUNCTIONS */

static struct page exporter_page;
static struct scatterlist exporter_sg[2];
static struct sg_table exporter_table;
static void setup(size_t size, phys_addr_t phys)
{
    assert(attachments == 0 && origin.refs == 0);
    free(origin.data);
    origin = (struct dma_buf){size, 0, malloc(size), &exporter_table}; assert(origin.data);
    memset(origin.data, 0x41, size);
    exporter_sg[0] = (struct scatterlist){&exporter_page, phys, 0x8000, size, false};
    exporter_table = (struct sg_table){exporter_sg, 1, 1};
    driver.scheduler[0] = &core3; driver.map_scheduler_index = 0;
    memset(maps, 0, sizeof(maps)); memset(unmapped, 0, sizeof(unmapped));
    errors = eio_errors = direct_error = probe_error = fallback_error = attach_error = 0;
    cpu_access_error = stage_map_error = fail_page = stage_maps = stage_unmaps = 0;
    assert(atomic64_read(&rga2_stage_active_count) == 0);
    assert(atomic64_read(&rga2_stage_active_bytes) == 0);
}
static struct rga_external_buffer external(int type)
{
    return (struct rga_external_buffer){type,
        type == RGA_DMA_BUFFER ? 7 : (u64)(uintptr_t)&origin,
        {.size = (int)origin.size}};
}
static void unmap_internal(struct rga_internal_buffer *b)
{ rga_dma_unmap_buf(b->dma_buffer); free(b->dma_buffer); b->dma_buffer = NULL; }
static void test_map_selection(void)
{
    for (int type = RGA_DMA_BUFFER; type <= RGA_DMA_BUFFER_PTR; type++) {
        struct rga_internal_buffer b = {0}; struct rga_job job = {.scheduler = &core2};
        setup(PAGE_SIZE, 0x10000); struct rga_external_buffer ex = external(type);
        assert(rga_mm_map_dma_buffer(&ex, &b, &job) == 0);
        assert(b.scheduler == &core2 && b.dma_buffer->map_dev == &dev2);
        assert(b.mm_flag & RGA_MEM_UNDER_4G); assert(!b.rga2_dma_incompatible);
        assert(maps[2] == 1 && maps[3] == 1 && unmapped[3] == 1);
        assert(b.dma_buffer->dma_addr == 0x8000 && errors == 0);
        struct rga_job_buffer low = {0}; int32_t use_dma = 0;
        s64 copied = atomic64_read(&rga2_stage_copy_in_bytes);
        assert(rga_mm_get_rga2_sgt(&job, &low, &b, DMA_TO_DEVICE, &use_dma) == origin.sgt);
        assert(use_dma && low.rga2_stage_count == 0 && stage_maps == 0);
        assert(atomic64_read(&rga2_stage_copy_in_bytes) == copied);
        unmap_internal(&b); assert(attachments == 0 && origin.refs == 0);

        setup(1024 * 1024, 0x100000000ULL); ex = external(type); direct_error = -EIO;
        assert(rga_mm_map_dma_buffer(&ex, &b, &job) == 0);
        assert(b.rga2_dma_incompatible && b.scheduler == &core2);
        assert(b.dma_buffer->map_dev == &dev3 && b.dma_buffer->dma_addr == 0x8000);
        assert(!(b.mm_flag & RGA_MEM_UNDER_4G) && b.phys_addr == 0);
        assert(maps[2] == 0 && maps[3] == 1 && errors == 0);
        unmap_internal(&b);
    }
    setup(PAGE_SIZE, 0x10000);
    struct rga_internal_buffer b = {0}; struct rga_job job = {.scheduler = &core3};
    struct rga_external_buffer ex = external(RGA_DMA_BUFFER);
    assert(rga_mm_map_dma_buffer(&ex, &b, &job) == 0);
    assert(maps[3] == 1 && maps[2] == 0 && b.dma_buffer->iova == 0x8000);
    unmap_internal(&b);
}
static void test_unknown_and_errors(void)
{
    for (int unknown = 0; unknown < 4; unknown++) {
        setup(PAGE_SIZE, 0x100000000ULL);
        if (unknown == 0) exporter_sg[0].page = NULL;
        if (unknown == 1) exporter_sg[0].bus = true;
        if (unknown == 2) exporter_sg[0].length = PAGE_SIZE / 2;
        if (unknown == 3) probe_error = -ENOMEM;
        direct_error = -EIO;
        struct rga_dma_buffer b = {0}; bool incompatible = false;
        struct rga_external_buffer ex = external(RGA_DMA_BUFFER_PTR);
        assert(rga_mm_map_dma_buffer_for_core(&ex, &b, &core2, &dev2, &incompatible) == 0);
        assert(incompatible && maps[2] == 1 && maps[3] == 2 && eio_errors == 1);
        rga_dma_unmap_buf(&b); assert(attachments == 0 && origin.refs == 0);
    }
    const int failures[] = {-ENOMEM, -EINVAL, -EACCES, -EIO};
    for (unsigned i = 0; i < ARRAY_SIZE(failures); i++) {
        setup(PAGE_SIZE, 0x10000); direct_error = failures[i]; fallback_error = -ENOSPC;
        struct rga_dma_buffer b = {0}; bool incompatible = false;
        struct rga_external_buffer ex = external(RGA_DMA_BUFFER);
        int expected = failures[i] == -EIO ? -ENOSPC : failures[i];
        assert(rga_mm_map_dma_buffer_for_core(&ex, &b, &core2, &dev2, &incompatible) == expected);
        assert(!incompatible && maps[3] == (failures[i] == -EIO ? 2 : 1));
        assert(errors >= 1 && attachments == 0 && origin.refs == 0);
    }
    setup(PAGE_SIZE, 0x100000000ULL); driver.scheduler[0] = NULL; direct_error = -EIO;
    struct rga_dma_buffer b = {0}; bool incompatible = false;
    struct rga_external_buffer ex = external(RGA_DMA_BUFFER);
    assert(rga_mm_map_dma_buffer_for_core(&ex, &b, &core2, &dev2, &incompatible) == -EIO);
    assert(maps[2] == 1 && maps[3] == 0 && origin.refs == 0);
    setup(PAGE_SIZE, 0x100000000ULL); attach_error = -EACCES;
    assert(rga_mm_map_dma_buffer_for_core(&ex, &b, &core2, &dev2, &incompatible) == -EACCES);
    assert(attachments == 0 && origin.refs == 0);
}
static void test_range_decision(void)
{
    setup(PAGE_SIZE, 0x10000);
    struct rga_dma_buffer b = {.dma_buf = &origin, .sgt = &exporter_table, .size = origin.size};
    assert(!rga_mm_rga2_preflight_stage(&b));
    exporter_sg[0].dma = UINT64_MAX; assert(!rga_mm_rga2_preflight_stage(&b));
    exporter_sg[0].phys = U32_MAX - PAGE_SIZE; assert(!rga_mm_rga2_preflight_stage(&b));
    exporter_sg[0].phys++; assert(rga_mm_rga2_preflight_stage(&b));
    exporter_sg[0].phys = UINT64_MAX - 1; assert(rga_mm_rga2_preflight_stage(&b));
    exporter_sg[0].length = 0; assert(!rga_mm_rga2_preflight_stage(&b));
    exporter_sg[0].length = SIZE_MAX; exporter_sg[1] = exporter_sg[0];
    exporter_table.orig_nents = 2; assert(!rga_mm_rga2_preflight_stage(&b));
}
static void test_shared_stage_and_terminal_status(void)
{
    for (int terminal = 0; terminal < 7; terminal++) {
        setup(PAGE_SIZE * 2, 0x100000000ULL);
        exporter_sg[0].length = PAGE_SIZE;
        exporter_sg[1] = (struct scatterlist){&exporter_page, 0x10000, 0x9000, PAGE_SIZE, false};
        exporter_table.orig_nents = 2; /* Mixed high/low origin pages, one DMA IOVA span. */
        struct rga_session session = {0};
        struct rga_job job = {.scheduler = &core2, .session = &session, .task_count = 2};
        INIT_LIST_HEAD(&job.rga2_stage_list);
        struct rga_internal_buffer b = {.type = RGA_DMA_BUFFER};
        struct rga_external_buffer ex = external(RGA_DMA_BUFFER);
        assert(rga_mm_map_dma_buffer(&ex, &b, &job) == 0);
        struct rga_job_buffer first = {0}, alias = {0}; int32_t dma = 0;
        s64 in = atomic64_read(&rga2_stage_copy_in_bytes);
        s64 out = atomic64_read(&rga2_stage_copy_out_bytes);
        s64 reuse = atomic64_read(&rga2_stage_reuse_count);
        struct sg_table *s = rga_mm_get_rga2_sgt(&job, &first, &b, DMA_TO_DEVICE, &dma);
        assert(!IS_ERR(s) && dma && first.rga2_stage_count == 1);
        struct rga_rga2_stage *a = first.rga2_stage[0];
        assert(memcmp(a->vaddr, origin.data, origin.size) == 0);
        memset((char *)a->vaddr + 16, 0x62, 64);
        assert(rga_mm_get_rga2_sgt(&job, &alias, &b, DMA_TO_DEVICE, &dma) == s);
        assert(alias.rga2_stage[0] == a && a->users == 2);
        assert(atomic64_read(&rga2_stage_reuse_count) == reuse + 1);
        assert(atomic64_read(&rga2_stage_copy_in_bytes) == in + (s64)origin.size);
        assert(atomic64_read(&rga2_stage_active_count) == 1 && stage_maps == 1);
        job.finished_count = 2; job.state = 1UL << RGA_JOB_STATE_FINISH;
        if (terminal == 1) job.ret = -EIO;
        if (terminal == 2) job.ret = -ECANCELED;
        if (terminal == 3) job.ret = -ETIMEDOUT;
        if (terminal == 4) job.state |= 1UL << RGA_JOB_STATE_INTR_ERR;
        if (terminal == 5) job.finished_count = 1;
        if (terminal == 6) job.state = 0;
        rga2_stage_put(&job, a, DMA_FROM_DEVICE);
        assert(origin.data[16] == 0x41 && a->users == 1);
        rga2_stage_put(&job, a, DMA_TO_DEVICE);
        assert(origin.data[16] == (terminal == 0 ? 0x62 : 0x41));
        assert(origin.data[0] == 0x41 && origin.data[80] == 0x41);
        assert(atomic64_read(&rga2_stage_copy_out_bytes) == out + (terminal == 0 ? (s64)origin.size : 0));
        assert(list_empty(&job.rga2_stage_list) && stage_unmaps == 1);
        assert(atomic64_read(&rga2_stage_active_count) == 0);
        assert(atomic64_read(&rga2_stage_active_bytes) == 0 && session.rga2_stage_active_bytes.value == 0);
        unmap_internal(&b); assert(origin.refs == 0 && attachments == 0);
    }
}
static void test_stage_failures_and_budget(void)
{
    for (int fault = 0; fault < 5; fault++) {
        setup(PAGE_SIZE, 0x100000000ULL);
        struct rga_session session = {0}; struct rga_job job = {.scheduler = &core2, .session = &session};
        INIT_LIST_HEAD(&job.rga2_stage_list);
        struct rga_dma_buffer mapped = {.dma_buf = &origin};
        struct rga_internal_buffer b = {.dma_buffer = &mapped};
        if (fault == 0) cpu_access_error = -EACCES;
        if (fault == 1) stage_map_error = -EIO;
        if (fault == 2) fail_page = 1;
        if (fault == 3) session.rga2_stage_active_bytes.value = RGA2_STAGE_SESSION_MAX_SIZE;
        if (fault == 4) rga2_stage_active_bytes.value = RGA2_STAGE_GLOBAL_MAX_SIZE;
        s64 fail = atomic64_read(&rga2_stage_failure_count);
        assert(IS_ERR(rga2_stage_get(&job, &b)));
        assert(atomic64_read(&rga2_stage_failure_count) == fail + 1);
        assert(origin.refs == 0 && list_empty(&job.rga2_stage_list));
        assert(atomic64_read(&rga2_stage_active_count) == 0);
        assert(session.rga2_stage_active_bytes.value == (fault == 3 ? RGA2_STAGE_SESSION_MAX_SIZE : 0));
        assert(atomic64_read(&rga2_stage_active_bytes) == (fault == 4 ? RGA2_STAGE_GLOBAL_MAX_SIZE : 0));
        rga2_stage_active_bytes.value = 0;
    }
    setup(PAGE_SIZE, 0x100000000ULL); origin.size = RGA2_STAGE_MAX_SIZE + 1;
    struct rga_session session = {0}; struct rga_job job = {.scheduler = &core2, .session = &session};
    INIT_LIST_HEAD(&job.rga2_stage_list);
    struct rga_dma_buffer mapped = {.dma_buf = &origin};
    struct rga_internal_buffer b = {.dma_buffer = &mapped};
    assert(PTR_ERR(rga2_stage_get(&job, &b)) == -E2BIG && origin.refs == 0);
}
static void test_read_only_and_copyback_failure(void)
{
    for (int write = 0; write < 2; write++) {
        setup(PAGE_SIZE, 0x100000000ULL);
        struct rga_session session = {0};
        struct rga_job job = {.scheduler = &core2, .session = &session,
            .task_count = 1, .finished_count = 1, .state = 1UL << RGA_JOB_STATE_FINISH};
        INIT_LIST_HEAD(&job.rga2_stage_list);
        struct rga_dma_buffer mapped = {.dma_buf = &origin};
        struct rga_internal_buffer b = {.dma_buffer = &mapped};
        struct rga_rga2_stage *a = rga2_stage_get(&job, &b);
        assert(!IS_ERR(a)); memset(a->vaddr, 0x62, origin.size);
        s64 failures = atomic64_read(&rga2_stage_failure_count);
        s64 out = atomic64_read(&rga2_stage_copy_out_bytes);
        if (write) cpu_access_error = -EACCES;
        rga2_stage_put(&job, a, write ? DMA_FROM_DEVICE : DMA_TO_DEVICE);
        assert(origin.data[16] == 0x41 && atomic64_read(&rga2_stage_copy_out_bytes) == out);
        assert(atomic64_read(&rga2_stage_failure_count) == failures + write);
        assert(job.ret == (write ? -EACCES : 0));
        assert(origin.refs == 0 && list_empty(&job.rga2_stage_list));
        assert(atomic64_read(&rga2_stage_active_count) == 0);
        assert(atomic64_read(&rga2_stage_active_bytes) == 0);
        assert(session.rga2_stage_active_bytes.value == 0);
    }
}
int main(void)
{
    test_map_selection(); test_unknown_and_errors(); test_range_decision();
    test_shared_stage_and_terminal_status(); test_stage_failures_and_budget();
    test_read_only_and_copyback_failure();
    free(origin.data); origin.data = NULL;
    puts("real RGA map/stage checks passed"); return 0;
}
