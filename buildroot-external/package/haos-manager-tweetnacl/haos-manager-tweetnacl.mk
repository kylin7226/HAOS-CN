################################################################################
#
# haos-manager-tweetnacl
#
################################################################################

HAOS_MANAGER_TWEETNACL_VERSION = 1.0.3
HAOS_MANAGER_TWEETNACL_SOURCE = tweetnacl-$(HAOS_MANAGER_TWEETNACL_VERSION).tgz
HAOS_MANAGER_TWEETNACL_SITE = https://registry.npmjs.org/tweetnacl/-
HAOS_MANAGER_TWEETNACL_LICENSE = Unlicense
HAOS_MANAGER_TWEETNACL_LICENSE_FILES = LICENSE

# The npm release bundle is used as-is; no npm install, lifecycle scripts or CDN.
define HAOS_MANAGER_TWEETNACL_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0644 $(@D)/nacl-fast.min.js \
		$(TARGET_DIR)/usr/share/haos-manager/vendor/nacl-fast.min.js
	$(INSTALL) -D -m 0644 $(@D)/LICENSE \
		$(TARGET_DIR)/usr/share/haos-manager/vendor/licenses/tweetnacl-LICENSE
endef

$(eval $(generic-package))
