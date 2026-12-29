/*
 * Out-of-tree build glue: build the Rockchip develop-6.12 Valhall kbase
 * against mainline Linux 6.18. Force-included from the package Kbuild so no
 * per-file #ifdefs are needed for the bulk of the API drift.
 */
#ifndef __MALI_KBASE_COMPAT_6_18_H__
#define __MALI_KBASE_COMPAT_6_18_H__

#include <linux/version.h>
#include <linux/hrtimer.h>
#include <linux/mm.h>

/* DDK base definitions absent from the kernel's trimmed mali_base_kernel.h */
#ifndef BASEP_MEM_PERFORM_JIT_TRIM
#define BASEP_MEM_PERFORM_JIT_TRIM (1u << 27)
#endif

#ifndef KBASE_REG_TILER_ALIGN_TOP
#define KBASE_REG_TILER_ALIGN_TOP (1u << 26)
#endif

#ifndef BASE_JIT_ALLOC_HEAP_INFO_IS_SIZE
#define BASE_JIT_ALLOC_HEAP_INFO_IS_SIZE (1u << 0)
#endif

/* hrtimer_init() became hrtimer_setup() (function passed as an argument) */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 17, 0)
#define kbase_hrtimer_init(timer, clock_id, mode, func) \
	hrtimer_setup((timer), (func), (clock_id), (mode))
#else
#define kbase_hrtimer_init(timer, clock_id, mode, func) \
	do { \
		hrtimer_init((timer), (clock_id), (mode)); \
		(timer)->function = (func); \
	} while (0)
#endif

/* hrtimer_init_on_stack() became hrtimer_setup_on_stack() */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 17, 0)
#define kbase_hrtimer_init_on_stack(timer, clock_id, mode, func) \
	hrtimer_setup_on_stack((timer), (func), (clock_id), (mode))
#else
#define kbase_hrtimer_init_on_stack(timer, clock_id, mode, func) \
	do { \
		hrtimer_init_on_stack((timer), (clock_id), (mode)); \
		(timer)->function = (func); \
	} while (0)
#endif

/* 6.18 stores the movable ops in a page flag (MovableOps) and drops the
 * address_space argument; the flag is cleared when the page goes back to the
 * buddy allocator, so the clear side is a no-op there. */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 18, 0)
#define kbase_set_page_movable(page, mapping) SetPageMovableOps(page)
#define kbase_clear_page_movable(page) do { (void)(page); } while (0)
#else
#define kbase_set_page_movable(page, mapping) __SetPageMovable(page, mapping)
#define kbase_clear_page_movable(page) __ClearPageMovable(page)
#endif

/* del_timer_sync() was renamed to timer_delete_sync() */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 15, 0)
#define del_timer_sync timer_delete_sync
#endif

/* The devicetree platform has no Rockchip OPP/regulator helpers (platform/rk) */
struct kbase_device;

static inline int kbase_platform_rk_init_opp_table(struct kbase_device *kbdev)
{
	(void)kbdev;

	return 0;
}

static inline void kbase_platform_rk_uninit_opp_table(struct kbase_device *kbdev)
{
	(void)kbdev;
}

static inline int kbase_platform_rk_enable_regulator(struct kbase_device *kbdev)
{
	(void)kbdev;

	return 0;
}

#endif /* __MALI_KBASE_COMPAT_6_18_H__ */
