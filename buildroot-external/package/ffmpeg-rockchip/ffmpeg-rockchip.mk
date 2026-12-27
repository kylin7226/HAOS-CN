################################################################################
#
# ffmpeg-rockchip (RKMPP/RGA hardware-accelerated FFmpeg)
#
################################################################################

# Fixed maintenance commit from the 8.1 series (RELEASE reports 8.1.3).
FFMPEG_ROCKCHIP_VERSION = 3214b34b1ab3deebe0ffe071b8441943c2474798
FFMPEG_ROCKCHIP_SITE = $(call github,nyanmisaka,ffmpeg-rockchip,$(FFMPEG_ROCKCHIP_VERSION))
FFMPEG_ROCKCHIP_LICENSE = GPL-3.0+
FFMPEG_ROCKCHIP_LICENSE_FILES = LICENSE.md COPYING.GPLv3
FFMPEG_ROCKCHIP_INSTALL_STAGING = YES
FFMPEG_ROCKCHIP_DEPENDENCIES = rockchip-mpp librga libdrm zlib host-pkgconf

# Fatal warnings prevent explicitly requested codecs from being silently disabled.
FFMPEG_ROCKCHIP_CONF_OPTS = \
	--prefix=/usr \
	--sysroot=$(STAGING_DIR) \
	--arch=aarch64 \
	--target-os=linux \
	--cross-prefix=$(TARGET_CROSS) \
	--host-cc="$(HOSTCC)" \
	--pkg-config=$(PKG_CONFIG_HOST_BINARY) \
	--enable-cross-compile \
	--enable-shared \
	--disable-static \
	--disable-doc \
	--disable-autodetect \
	--disable-stripping \
	--fatal-warnings \
	--enable-pthreads \
	--enable-gpl \
	--enable-version3 \
	--enable-libdrm \
	--enable-zlib \
	--enable-rkmpp \
	--enable-rkrga \
	--enable-decoder=h264_rkmpp,hevc_rkmpp,vp9_rkmpp,av1_rkmpp \
	--enable-encoder=h264_rkmpp,hevc_rkmpp,mjpeg_rkmpp \
	--enable-filter=scale_rkrga,vpp_rkrga

define FFMPEG_ROCKCHIP_CONFIGURE_CMDS
	(cd $(@D) && $(TARGET_MAKE_ENV) ./configure \
		--extra-cflags="$(TARGET_CFLAGS)" \
		--extra-ldflags="$(TARGET_LDFLAGS)" \
		$(FFMPEG_ROCKCHIP_CONF_OPTS))
endef

define FFMPEG_ROCKCHIP_BUILD_CMDS
	$(TARGET_MAKE_ENV) $(MAKE) -C $(@D)
endef

define FFMPEG_ROCKCHIP_INSTALL_STAGING_CMDS
	$(TARGET_MAKE_ENV) $(MAKE) -C $(@D) DESTDIR=$(STAGING_DIR) install-libs install-headers
endef

define FFMPEG_ROCKCHIP_INSTALL_TARGET_CMDS
	$(TARGET_MAKE_ENV) $(MAKE) -C $(@D) DESTDIR=$(TARGET_DIR) install
endef

$(eval $(generic-package))
