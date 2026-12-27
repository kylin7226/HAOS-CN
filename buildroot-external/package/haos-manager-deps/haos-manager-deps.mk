################################################################################
#
# haos-manager-deps
#
################################################################################

# Verified against home-assistant/buildroot at
# c3ac9875ad93f900966d2fcba705665be6fe77c7 (19.0 dev). Do not change the global Python
# installation commands: even pyinstaller.py's cleanup must be private.
HAOS_MANAGER_PYTHON_DIR = $(TARGET_DIR)/usr/lib/haos-manager-python
HAOS_MANAGER_DEPS_PKGDIR = $(BR2_EXTERNAL_HAOS_PATH)/package/haos-manager-deps

# Official host package versions are locked here as well as in build.lock.json.
# Refuse a changed baseline rather than silently resolving newer build tools.
HAOS_MANAGER_BUILD_VERSION_PINS = \
	PYTHON_PYPA_BUILD:1.2.2 PYTHON_INSTALLER:0.7.0 PYTHON_FLIT_CORE:3.11.0 \
	PYTHON_SETUPTOOLS:80.9.0 PYTHON_WHEEL:0.45.1 PYTHON_PACKAGING:24.2 \
	PYTHON_PYPROJECT_HOOKS:1.2.0 PYTHON_CYTHON:3.1.2 PYTHON_PKGCONFIG:1.5.5 \
	PYTHON_POETRY_CORE:2.0.1 PYTHON_EXPANDVARS:0.12.0 PYTHON_HATCHLING:1.27.0 \
	PYTHON_HATCH_VCS:0.4.0 PYTHON_HATCH_FANCY_PYPI_README:24.1.0 \
	PYTHON_SETUPTOOLS_SCM:8.1.0 PYTHON_PATHSPEC:0.12.1 PYTHON_PLUGGY:1.5.0 \
	PYTHON_TROVE_CLASSIFIERS:2025.9.11.17 PYTHON_TYPING_EXTENSIONS:4.12.2 \
	PYTHON_CALVER:2022.6.26

# These macros are expanded at recipe execution, after external.mk has loaded
# every package .mk. No include inside a Python package may change pkgname.
define HAOS_MANAGER_PYTHON_CHECK_VERSION
	test "$(PYTHON3_VERSION)" = "3.12.16"
	$(foreach pin,$(HAOS_MANAGER_BUILD_VERSION_PINS),\
		test "$($(word 1,$(subst :, ,$(pin)))_VERSION)" = \
			"$(word 2,$(subst :, ,$(pin)))"$(sep))
	$(HOST_DIR)/bin/python3 -I -c \
		'import sys; assert sys.version_info[:3] == (3, 12, 16), sys.version'
endef

define HAOS_MANAGER_PYTHON_CHECK_WHEEL
	$(HOST_DIR)/bin/python3 $(HAOS_MANAGER_DEPS_PKGDIR)/check-wheel.py \
		$(@D)/dist $(if $($(PKG)_HAOS_NATIVE),--native) \
		$(foreach module,$($(PKG)_HAOS_NATIVE_MODULES),--module $(module))
endef

# Override INSTALL_TARGET_CMDS in each private Python package *before*
# python-package is evaluated. All wheel schemes stay below the private root;
# never install globally and move/delete files afterward. Staging is disabled.
define HAOS_MANAGER_PYTHON_INSTALL
	$(HAOS_MANAGER_PYTHON_CHECK_WHEEL)
	(cd $(@D); $(HOST_PKG_PYTHON_ENV) $(HOST_DIR)/bin/python3 \
		$(TOPDIR)/support/scripts/pyinstaller.py dist/*.whl \
		--interpreter=/usr/bin/python3 --script-kind=posix \
		--purelib=$(HAOS_MANAGER_PYTHON_DIR) \
		--platlib=$(HAOS_MANAGER_PYTHON_DIR) \
		--headers=$(HAOS_MANAGER_PYTHON_DIR)/.headers \
		--scripts=$(HAOS_MANAGER_PYTHON_DIR)/.bin \
		--data=$(HAOS_MANAGER_PYTHON_DIR))
	$(foreach license,$($(PKG)_LICENSE_FILES),\
		$(INSTALL) -D -m 0644 $(@D)/$(license) \
			$(HAOS_MANAGER_PYTHON_DIR)/.licenses/$(call LOWERCASE,$(PKG))/$(license)$(sep))
endef

HAOS_MANAGER_DEPS_VERSION = 1
HAOS_MANAGER_DEPS_SOURCE =
HAOS_MANAGER_DEPS_DEPENDENCIES = \
	haos-manager-aiohttp \
	haos-manager-xterm-addon-fit \
	haos-manager-tweetnacl

define HAOS_MANAGER_DEPS_INSTALL_TARGET_CMDS
	$(foreach lock,python.lock.json build.lock.json assets.lock.json,\
		$(INSTALL) -D -m 0644 $(HAOS_MANAGER_DEPS_PKGDIR)/$(lock) \
			$(TARGET_DIR)/usr/share/haos-manager/dependencies/$(lock)$(sep))
endef

$(eval $(generic-package))
