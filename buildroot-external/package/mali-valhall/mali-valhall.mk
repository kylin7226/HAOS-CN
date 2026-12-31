################################################################################
#
# mali-valhall (Rockchip BSP Mali Valhall kbase, out-of-tree)
#
# Vendor Mali-G610 (Valhall, CSF) kernel driver taken from the Rockchip
# develop-6.12 BSP kernel (drivers/gpu/arm/valhall). Built out-of-tree against
# the image kernel with the kernel-module infrastructure, like rknpu, and
# installed as valhall_kbase.ko. The module exposes /dev/mali0 and is the
# kernel side of the vendor Mali (libmali) graphics stack.
#
################################################################################

# Expand pkgdir immediately: the rsync recipe expands SITE after the Buildroot
# top-level Makefile has included docs/manual/manual.mk, and pkgdir is
# $(dir $(lastword $(MAKEFILE_LIST)), so a lazy = would resolve to docs/manual
# and the build dir would miss Kbuild.
MALI_VALHALL_VERSION = 470f9dccbdc42e7b8a824d0a5c5640a10e9457d2
MALI_VALHALL_SITE := $(pkgdir)
MALI_VALHALL_SITE_METHOD = local
MALI_VALHALL_LICENSE = GPL-2.0
MALI_VALHALL_LICENSE_FILES = LICENSE
MALI_VALHALL_DEPENDENCIES = linux

# MALI_VALHALL is not a mainline Kconfig symbol, so `make olddefconfig` drops it
# from the kernel .config and obj-$(CONFIG_MALI_VALHALL) would expand to nothing.
# Pass it on the kbuild command line (command-line variables win over .config),
# together with the platform directory the Kbuild derives from
# CONFIG_MALI_VALHALL_PLATFORM_NAME. The board kernel.config repeats both for
# documentation and for the CI symbol check.
MALI_VALHALL_MODULE_MAKE_OPTS = CONFIG_MALI_VALHALL=m \
	CONFIG_MALI_VALHALL_PLATFORM_NAME=devicetree \
	CONFIG_MALI_VALHALL_CSF_SUPPORT=y \
	CONFIG_MALI_VALHALL_DEVFREQ=y \
	CONFIG_MALI_VALHALL_REAL_HW=y \
	CONFIG_MALI_CSF_INCLUDE_FW=y

# The CSF firmware is embedded in the module (mali_csffw.h), so the rootfs
# firmware is only a fallback.

$(eval $(kernel-module))
$(eval $(generic-package))
