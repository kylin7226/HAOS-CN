################################################################################
#
# haos-manager-xterm-addon-fit
#
################################################################################

HAOS_MANAGER_XTERM_ADDON_FIT_VERSION = 0.11.0
HAOS_MANAGER_XTERM_ADDON_FIT_SOURCE = addon-fit-$(HAOS_MANAGER_XTERM_ADDON_FIT_VERSION).tgz
HAOS_MANAGER_XTERM_ADDON_FIT_SITE = https://registry.npmjs.org/@xterm/addon-fit/-
HAOS_MANAGER_XTERM_ADDON_FIT_LICENSE = MIT
HAOS_MANAGER_XTERM_ADDON_FIT_LICENSE_FILES = LICENSE
HAOS_MANAGER_XTERM_ADDON_FIT_DEPENDENCIES = haos-manager-xterm

# Assemble the upstream release bundles, not the npm development workspace.
define HAOS_MANAGER_XTERM_ADDON_FIT_BUILD_CMDS
	$(foreach asset,addon-fit.js addon-fit.mjs addon-fit.js.map addon-fit.mjs.map,\
		$(INSTALL) -D -m 0644 $(@D)/lib/$(asset) \
			$(@D)/haos-assets/$(asset)$(sep))
endef

define HAOS_MANAGER_XTERM_ADDON_FIT_INSTALL_TARGET_CMDS
	$(foreach asset,addon-fit.js addon-fit.mjs addon-fit.js.map addon-fit.mjs.map,\
		$(INSTALL) -D -m 0644 $(@D)/haos-assets/$(asset) \
			$(TARGET_DIR)/usr/share/haos-manager/vendor/$(asset)$(sep))
	$(INSTALL) -D -m 0644 $(@D)/LICENSE \
		$(TARGET_DIR)/usr/share/haos-manager/vendor/licenses/addon-fit-LICENSE
endef

$(eval $(generic-package))
