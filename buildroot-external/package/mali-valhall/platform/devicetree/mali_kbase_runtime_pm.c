// SPDX-License-Identifier: GPL-2.0 WITH Linux-syscall-note
/*
 *
 * (C) COPYRIGHT 2015-2025 ARM Limited. All rights reserved.
 *
 * This program is free software and is provided to you under the terms of the
 * GNU General Public License version 2 as published by the Free Software
 * Foundation, and any use by you of this program is subject to the terms
 * of such GNU license.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, you can access it online at
 * http://www.gnu.org/licenses/gpl-2.0.html.
 *
 */

#include <mali_kbase.h>
#include <mali_kbase_io.h>
#include <mali_kbase_defs.h>
#include <device/mali_kbase_device.h>
#include <linux/pm_runtime.h>
#include <linux/clk.h>
#include <linux/regulator/consumer.h>
#include <linux/mutex.h>
#include <linux/slab.h>

#include "mali_kbase_config_platform.h"

struct kbase_dt_pm_context {
	struct kbase_device *kbdev;
	struct mutex lock;
	bool is_powered;
	bool is_regulator_on;
	bool is_clk_on;
};

static struct kbase_dt_pm_context *kbase_dt_pm_get(struct kbase_device *kbdev)
{
	return (struct kbase_dt_pm_context *)kbdev->platform_context;
}

static int enable_gpu_power_control(struct kbase_device *kbdev)
{
	struct kbase_dt_pm_context *ctx = kbase_dt_pm_get(kbdev);
	unsigned int i;
	int err;

#if defined(CONFIG_REGULATOR)
	if (!ctx->is_regulator_on) {
		for (i = 0; i < kbdev->nr_regulators; i++) {
			if (WARN_ON(!kbdev->regulators[i]))
				continue;
			err = regulator_enable(kbdev->regulators[i]);
			if (err) {
				dev_err(kbdev->dev, "Failed to enable regulator %u (%d)\n", i,
					err);
				while (i > 0) {
					i--;
					if (kbdev->regulators[i])
						regulator_disable(kbdev->regulators[i]);
				}
				return err;
			}
		}
		ctx->is_regulator_on = true;
	}
#endif

	if (!ctx->is_clk_on) {
		for (i = 0; i < kbdev->nr_clocks; i++) {
			if (WARN_ON(!kbdev->clocks[i]))
				continue;
			err = clk_prepare_enable(kbdev->clocks[i]);
			if (err) {
				dev_err(kbdev->dev, "Failed to enable clock %u (%d)\n", i, err);
				while (i > 0) {
					i--;
					if (kbdev->clocks[i])
						clk_disable_unprepare(kbdev->clocks[i]);
				}
				return err;
			}
		}
		ctx->is_clk_on = true;
	}

	return 0;
}

static void disable_gpu_power_control(struct kbase_device *kbdev)
{
	struct kbase_dt_pm_context *ctx = kbase_dt_pm_get(kbdev);
	unsigned int i;

	if (ctx->is_clk_on) {
		for (i = 0; i < kbdev->nr_clocks; i++) {
			if (kbdev->clocks[i])
				clk_disable_unprepare(kbdev->clocks[i]);
		}
		ctx->is_clk_on = false;
	}

#if defined(CONFIG_REGULATOR)
	if (ctx->is_regulator_on) {
		for (i = 0; i < kbdev->nr_regulators; i++) {
			if (kbdev->regulators[i])
				regulator_disable(kbdev->regulators[i]);
		}
		ctx->is_regulator_on = false;
	}
#endif
}

static int pm_callback_power_on(struct kbase_device *kbdev)
{
	struct kbase_dt_pm_context *ctx = kbase_dt_pm_get(kbdev);
	unsigned long flags;
	int err;
	int ret = 1;

	if (!ctx)
		return -ENODEV;

	dev_dbg(kbdev->dev, "%s %pK\n", __func__, (void *)kbdev->dev->pm_domain);

	spin_lock_irqsave(&kbdev->hwaccess_lock, flags);
	WARN_ON(kbase_io_is_gpu_powered(kbdev));
	if (likely(kbdev->csf.firmware_inited)) {
		WARN_ON(!atomic_read(&kbdev->pm.active_count));
		WARN_ON(kbdev->pm.runtime_active);
	}
	spin_unlock_irqrestore(&kbdev->hwaccess_lock, flags);

	mutex_lock(&ctx->lock);

	if (ctx->is_powered) {
		ret = 0;
		goto out;
	}

	/* vdd_gpu must be enabled before the GPU power domain is resumed. */
	err = enable_gpu_power_control(kbdev);
	if (err) {
		ret = err;
		goto out;
	}

	if (pm_runtime_enabled(kbdev->dev)) {
		/* Resume the GPU power domain (genpd) before the caller writes
		 * any GPU registers, otherwise the register access faults.
		 */
		err = pm_runtime_get_sync(kbdev->dev);
		if (err < 0) {
			dev_err(kbdev->dev, "Failed to runtime resume GPU (%d)\n", err);
			disable_gpu_power_control(kbdev);
			ret = err;
			goto out;
		} else if (err == 1) {
			/* Power domain was still active, GPU state is intact. */
			ret = 0;
		}
	}

	ctx->is_powered = true;

out:
	mutex_unlock(&ctx->lock);
	return ret;
}

static void pm_callback_power_off(struct kbase_device *kbdev)
{
	struct kbase_dt_pm_context *ctx = kbase_dt_pm_get(kbdev);
	unsigned long flags;
	int err;

	if (!ctx)
		return;

	dev_dbg(kbdev->dev, "%s\n", __func__);

	spin_lock_irqsave(&kbdev->hwaccess_lock, flags);
	WARN_ON(kbase_io_is_gpu_powered(kbdev));
	if (likely(kbdev->csf.firmware_inited)) {
		if (IS_ENABLED(CONFIG_MALI_VALHALL_DEBUG))
			WARN_ON(kbase_csf_scheduler_get_nr_active_csgs(kbdev) &&
				!kbase_io_is_aw_removed(kbdev));
		WARN_ON(kbdev->pm.backend.mcu_state != KBASE_MCU_OFF);
	}
	spin_unlock_irqrestore(&kbdev->hwaccess_lock, flags);

	mutex_lock(&ctx->lock);

	if (!ctx->is_powered) {
		mutex_unlock(&ctx->lock);
		return;
	}

	/* The GPU is marked powered off, so the runtime suspend callback exits
	 * early and this only powers down the GPU power domain.
	 */
	if (pm_runtime_enabled(kbdev->dev)) {
		err = pm_runtime_put_sync_suspend(kbdev->dev);
		if (err)
			dev_warn(kbdev->dev, "Failed to runtime suspend GPU (%d)\n", err);
	}

	disable_gpu_power_control(kbdev);
	ctx->is_powered = false;
	mutex_unlock(&ctx->lock);
}

static int kbase_device_runtime_init(struct kbase_device *kbdev)
{
	return 0;
}

static void kbase_device_runtime_disable(struct kbase_device *kbdev)
{
}

static int kbase_platform_dt_init(struct kbase_device *kbdev)
{
	struct kbase_dt_pm_context *ctx;

	ctx = kzalloc(sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;

	ctx->kbdev = kbdev;
	mutex_init(&ctx->lock);
	kbdev->platform_context = ctx;
	pm_runtime_enable(kbdev->dev);

	return 0;
}

static void kbase_platform_dt_term(struct kbase_device *kbdev)
{
	struct kbase_dt_pm_context *ctx = kbase_dt_pm_get(kbdev);

	pm_runtime_disable(kbdev->dev);
	kbdev->platform_context = NULL;
	kfree(ctx);
}

struct kbase_platform_funcs_conf platform_funcs = {
	.platform_init_func = kbase_platform_dt_init,
	.platform_term_func = kbase_platform_dt_term,
};

static int pm_callback_runtime_on(struct kbase_device *kbdev)
{
	dev_dbg(kbdev->dev, "%s\n", __func__);

	return 0;
}

static void pm_callback_runtime_off(struct kbase_device *kbdev)
{
	dev_dbg(kbdev->dev, "%s\n", __func__);
}

static void pm_callback_resume(struct kbase_device *kbdev)
{
	int ret = pm_callback_runtime_on(kbdev);

	WARN_ON(ret);
}

static void pm_callback_suspend(struct kbase_device *kbdev)
{
	pm_callback_runtime_off(kbdev);
}

struct kbase_pm_callback_conf pm_callbacks = {
	.power_on_callback = pm_callback_power_on,
	.power_off_callback = pm_callback_power_off,
	.power_suspend_callback = pm_callback_suspend,
	.power_resume_callback = pm_callback_resume,
	.power_runtime_init_callback = kbase_device_runtime_init,
	.power_runtime_term_callback = kbase_device_runtime_disable,
	.power_runtime_on_callback = pm_callback_runtime_on,
	.power_runtime_off_callback = pm_callback_runtime_off,
};
