################################################################################
#
# haos-rock5b-metrics
#
################################################################################

# rkmon v0.4.0; keep the full approved commit and original module identity.
HAOS_ROCK5B_METRICS_VERSION = c131d5526dc2f55218656bc6bad8715be3e4bb62
HAOS_ROCK5B_METRICS_SITE = $(call github,isac322,rkmon,$(HAOS_ROCK5B_METRICS_VERSION))
HAOS_ROCK5B_METRICS_LICENSE = MIT
HAOS_ROCK5B_METRICS_LICENSE_FILES = LICENSE
HAOS_ROCK5B_METRICS_GOMOD = github.com/isac322/rkmon
HAOS_ROCK5B_METRICS_BUILD_TARGETS = cmd/rkmon-export
HAOS_ROCK5B_METRICS_BIN_NAME = rkmon-export
# The fixed Buildroot golang-package installs $(INSTALL_BINS), which defaults
# to RAWNAME rather than BIN_NAME; without this the install step would look
# for bin/haos-rock5b-metrics, which the build never produces.
HAOS_ROCK5B_METRICS_INSTALL_BINS = rkmon-export
HAOS_ROCK5B_METRICS_GO_ENV = CGO_ENABLED=0 GOOS=linux GOARCH=arm64 GOTOOLCHAIN=local GOWORK=off
HAOS_ROCK5B_METRICS_TAGS = netgo osusergo

# golang-package vendors the unpatched upstream module at download time.
# The normalized -go2.tar.gz hash in the .hash file was generated locally
# with Go 1.27.3 and the fixed Buildroot's own go-post-process/helpers;
# never substitute the raw GitHub tarball hash and never skip checking it.
# No service, TUI binary, or hardware-writing helper is installed here.

define HAOS_ROCK5B_METRICS_REQUIRE_SOURCE_HASH
	grep -Eq '^sha256[[:space:]]+[0-9a-f]{64}[[:space:]]+haos-rock5b-metrics-$(HAOS_ROCK5B_METRICS_VERSION)-go2.tar.gz$$' \
		$(BR2_EXTERNAL_HAOS_PATH)/package/haos-rock5b-metrics/haos-rock5b-metrics.hash || \
		{ printf '%s\n' 'ERROR: approved Buildroot rkmon vendor archive hash is pending; refusing an unchecked build'; exit 1; }
endef
HAOS_ROCK5B_METRICS_PRE_DOWNLOAD_HOOKS += HAOS_ROCK5B_METRICS_REQUIRE_SOURCE_HASH

$(eval $(golang-package))
