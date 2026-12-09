################################################################################
#
# haos-manager-yarl
#
################################################################################

HAOS_MANAGER_YARL_VERSION = 1.25.1
HAOS_MANAGER_YARL_SOURCE = yarl-$(HAOS_MANAGER_YARL_VERSION).tar.gz
HAOS_MANAGER_YARL_SITE = https://files.pythonhosted.org/packages/75/16/e8be8e2fb175bbf41a0680381a319f1199fae256588241a2ac8677eafb49
HAOS_MANAGER_YARL_SETUP_TYPE = setuptools
HAOS_MANAGER_YARL_LICENSE = Apache-2.0
HAOS_MANAGER_YARL_LICENSE_FILES = LICENSE
HAOS_MANAGER_YARL_DEPENDENCIES = \
	haos-manager-idna \
	haos-manager-multidict \
	haos-manager-propcache \
	host-python-cython \
	host-python-expandvars
# The release backend dynamically requires Cython >= 3.1.2 for native wheels.
HAOS_MANAGER_YARL_BUILD_OPTS = -Cpure-python=false
HAOS_MANAGER_YARL_HAOS_NATIVE = YES
HAOS_MANAGER_YARL_HAOS_NATIVE_MODULES = yarl/_quoting_c
HAOS_MANAGER_YARL_ENV = PIP_NO_INDEX=1
HAOS_MANAGER_YARL_INSTALL_STAGING = NO
HAOS_MANAGER_YARL_PRE_BUILD_HOOKS += HAOS_MANAGER_PYTHON_CHECK_VERSION
HAOS_MANAGER_YARL_POST_BUILD_HOOKS += HAOS_MANAGER_PYTHON_CHECK_WHEEL

define HAOS_MANAGER_YARL_INSTALL_TARGET_CMDS
	$(HAOS_MANAGER_PYTHON_INSTALL)
endef

$(eval $(python-package))
