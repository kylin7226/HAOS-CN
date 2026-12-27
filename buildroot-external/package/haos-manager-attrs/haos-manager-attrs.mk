################################################################################
#
# haos-manager-attrs
#
################################################################################

HAOS_MANAGER_ATTRS_VERSION = 25.3.0
HAOS_MANAGER_ATTRS_SOURCE = attrs-$(HAOS_MANAGER_ATTRS_VERSION).tar.gz
HAOS_MANAGER_ATTRS_SITE = https://files.pythonhosted.org/packages/5a/b0/1367933a8532ee6ff8d63537de4f1177af4bff9f3e829baf7331f595bb24
HAOS_MANAGER_ATTRS_SETUP_TYPE = hatch
HAOS_MANAGER_ATTRS_LICENSE = MIT
HAOS_MANAGER_ATTRS_LICENSE_FILES = LICENSE
HAOS_MANAGER_ATTRS_DEPENDENCIES = host-python-hatch-fancy-pypi-readme host-python-hatch-vcs
HAOS_MANAGER_ATTRS_ENV = PIP_NO_INDEX=1
HAOS_MANAGER_ATTRS_INSTALL_STAGING = NO
HAOS_MANAGER_ATTRS_PRE_BUILD_HOOKS += HAOS_MANAGER_PYTHON_CHECK_VERSION
HAOS_MANAGER_ATTRS_POST_BUILD_HOOKS += HAOS_MANAGER_PYTHON_CHECK_WHEEL

define HAOS_MANAGER_ATTRS_INSTALL_TARGET_CMDS
	$(HAOS_MANAGER_PYTHON_INSTALL)
endef

$(eval $(python-package))
