################################################################################
#
# rockchip-mpp (librockchip_mpp)
#
################################################################################

# The pinned commit still reports pkg-config 1.3.10, not a new release version.
ROCKCHIP_MPP_VERSION = 9b56348cc61393c84662e6d6dd78feae67773a36
ROCKCHIP_MPP_SITE = $(call github,rockchip-linux,mpp,$(ROCKCHIP_MPP_VERSION))
ROCKCHIP_MPP_LICENSE = Apache-2.0
ROCKCHIP_MPP_LICENSE_FILES = LICENSES/Apache-2.0
ROCKCHIP_MPP_INSTALL_STAGING = YES
ROCKCHIP_MPP_DEPENDENCIES = libdrm

ROCKCHIP_MPP_CONF_OPTS = \
	-DBUILD_SHARED_LIBS=ON \
	-DBUILD_TEST=OFF \
	-DCMAKE_INSTALL_LIBDIR=lib \
	-DCMAKE_INSTALL_INCLUDEDIR=include

# Upstream always defines static/VPU targets; restrict build and install to shared MPP.
ROCKCHIP_MPP_BUILD_OPTS = --target rockchip_mpp

define ROCKCHIP_MPP_INSTALL_STAGING_CMDS
	mkdir -p $(STAGING_DIR)/usr/lib $(STAGING_DIR)/usr/include/rockchip
	cp -dpf $(ROCKCHIP_MPP_BUILDDIR)/mpp/librockchip_mpp.so* $(STAGING_DIR)/usr/lib/
	$(INSTALL) -m 0644 $(@D)/inc/*.h $(STAGING_DIR)/usr/include/rockchip/
	$(INSTALL) -D -m 0644 $(ROCKCHIP_MPP_BUILDDIR)/rockchip_mpp.pc \
		$(STAGING_DIR)/usr/lib/pkgconfig/rockchip_mpp.pc
endef

define ROCKCHIP_MPP_INSTALL_TARGET_CMDS
	mkdir -p $(TARGET_DIR)/usr/lib
	cp -dpf $(ROCKCHIP_MPP_BUILDDIR)/mpp/librockchip_mpp.so* $(TARGET_DIR)/usr/lib/
endef

$(eval $(cmake-package))
