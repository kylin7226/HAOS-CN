################################################################################
#
# haos-manager-aiohttp
#
################################################################################

HAOS_MANAGER_AIOHTTP_VERSION = 3.14.5
HAOS_MANAGER_AIOHTTP_SOURCE = aiohttp-$(HAOS_MANAGER_AIOHTTP_VERSION).tar.gz
HAOS_MANAGER_AIOHTTP_SITE = https://files.pythonhosted.org/packages/6c/4c/bdccd81e9ee225b69c60e7766c9a5b05364f118f4d383713b89a682d772d
HAOS_MANAGER_AIOHTTP_SETUP_TYPE = setuptools
# llhttp is bundled by this exact sdist; do not omit its MIT license.
HAOS_MANAGER_AIOHTTP_LICENSE = Apache-2.0 AND MIT
HAOS_MANAGER_AIOHTTP_LICENSE_FILES = LICENSE.txt vendor/llhttp/LICENSE
HAOS_MANAGER_AIOHTTP_DEPENDENCIES = \
	haos-manager-aiohappyeyeballs \
	haos-manager-aiosignal \
	haos-manager-attrs \
	haos-manager-frozenlist \
	haos-manager-multidict \
	haos-manager-propcache \
	haos-manager-typing-extensions \
	haos-manager-yarl \
	host-python-pkgconfig
# The sdist supplies generated C and llhttp; no npm/Cython generation of
# aiohttp itself is needed. Native wheels are mandatory, not a fallback.
HAOS_MANAGER_AIOHTTP_HAOS_NATIVE = YES
HAOS_MANAGER_AIOHTTP_HAOS_NATIVE_MODULES = aiohttp/_http_parser aiohttp/_http_writer aiohttp/_websocket/mask aiohttp/_websocket/reader_c
HAOS_MANAGER_AIOHTTP_ENV = PIP_NO_INDEX=1 AIOHTTP_NO_EXTENSIONS= AIOHTTP_USE_SYSTEM_DEPS= USE_SYSTEM_DEPS=
HAOS_MANAGER_AIOHTTP_INSTALL_STAGING = NO
HAOS_MANAGER_AIOHTTP_PRE_BUILD_HOOKS += HAOS_MANAGER_PYTHON_CHECK_VERSION
HAOS_MANAGER_AIOHTTP_POST_BUILD_HOOKS += HAOS_MANAGER_PYTHON_CHECK_WHEEL

define HAOS_MANAGER_AIOHTTP_INSTALL_TARGET_CMDS
	$(HAOS_MANAGER_PYTHON_INSTALL)
endef

$(eval $(python-package))
