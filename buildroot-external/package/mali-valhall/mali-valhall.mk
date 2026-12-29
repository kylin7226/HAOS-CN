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

MALI_VALHALL_VERSION = 470f9dccbdc42e7b8a824d0a5c5640a10e9457d2
MALI_VALHALL_SITE = $(pkgdir)
MALI_VALHALL_SITE_METHOD = local
MALI_VALHALL_LICENSE = GPL-2.0
MALI_VALHALL_LICENSE_FILES = LICENSE
MALI_VALHALL_DEPENDENCIES = linux

# The package Kbuild reads CONFIG_MALI_VALHALL and
# CONFIG_MALI_VALHALL_PLATFORM_NAME from the kernel .config (see
# board/radxa/rock5b/kernel.config), so no MODULE_MAKE_OPTS are needed. The
# CSF firmware is embedded in the module (mali_csffw.h), so the rootfs firmware
# is only a fallback.

$(eval $(kernel-module))
$(eval $(generic-package))
