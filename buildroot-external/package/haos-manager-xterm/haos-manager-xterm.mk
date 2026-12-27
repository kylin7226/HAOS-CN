################################################################################
#
# haos-manager-xterm
#
################################################################################

HAOS_MANAGER_XTERM_VERSION = 6.0.0
HAOS_MANAGER_XTERM_SOURCE = xterm-$(HAOS_MANAGER_XTERM_VERSION).tgz
HAOS_MANAGER_XTERM_SITE = https://registry.npmjs.org/@xterm/xterm/-
HAOS_MANAGER_XTERM_LICENSE = MIT
HAOS_MANAGER_XTERM_LICENSE_FILES = LICENSE

# The npm release already contains the upstream browser bundles. Assemble
# local assets without running npm, lifecycle scripts or a TypeScript build.
define HAOS_MANAGER_XTERM_BUILD_CMDS
	$(INSTALL) -D -m 0644 $(@D)/lib/xterm.js $(@D)/haos-assets/xterm.js
	$(INSTALL) -D -m 0644 $(@D)/lib/xterm.mjs $(@D)/haos-assets/xterm.mjs
	$(INSTALL) -D -m 0644 $(@D)/lib/xterm.js.map $(@D)/haos-assets/xterm.js.map
	$(INSTALL) -D -m 0644 $(@D)/lib/xterm.mjs.map $(@D)/haos-assets/xterm.mjs.map
	$(INSTALL) -D -m 0644 $(@D)/css/xterm.css $(@D)/haos-assets/xterm.css
endef

define HAOS_MANAGER_XTERM_INSTALL_TARGET_CMDS
	$(foreach asset,xterm.js xterm.mjs xterm.js.map xterm.mjs.map xterm.css,\
		$(INSTALL) -D -m 0644 $(@D)/haos-assets/$(asset) \
			$(TARGET_DIR)/usr/share/haos-manager/vendor/$(asset)$(sep))
	$(INSTALL) -D -m 0644 $(@D)/LICENSE \
		$(TARGET_DIR)/usr/share/haos-manager/vendor/licenses/xterm-LICENSE
endef

$(eval $(generic-package))
