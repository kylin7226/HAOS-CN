################################################################################
#
# haos-rock5b-manager
#
################################################################################

HAOS_ROCK5B_MANAGER_VERSION = 0.1.0
HAOS_ROCK5B_MANAGER_SITE = $(BR2_EXTERNAL_HAOS_PATH)/package/haos-rock5b-manager
HAOS_ROCK5B_MANAGER_SITE_METHOD = local
HAOS_ROCK5B_MANAGER_LICENSE = Apache-2.0
HAOS_ROCK5B_MANAGER_LICENSE_FILES = LICENSE
HAOS_ROCK5B_MANAGER_DEPENDENCIES = python3 openssl haos-rock5b-metrics haos-manager-deps

HAOS_ROCK5B_MANAGER_USERS = haos-manager -1 haos-manager -1 * - /sbin/nologin - Host manager

define HAOS_ROCK5B_MANAGER_INSTALL_TARGET_CMDS
	mkdir -p $(TARGET_DIR)/usr/lib/haos-manager $(TARGET_DIR)/usr/share/haos-manager
	cp -a $(@D)/src/haos_manager $(TARGET_DIR)/usr/lib/haos-manager/
	cp -a $(@D)/assets/. $(TARGET_DIR)/usr/share/haos-manager/
	find $(TARGET_DIR)/usr/lib/haos-manager -name __pycache__ -type d -exec rm -r {} +
	$(INSTALL) -D -m 0755 $(@D)/sbin/haos-manager \
		$(TARGET_DIR)/usr/sbin/haos-manager
	$(INSTALL) -D -m 0644 $(@D)/tmpfiles.d/haos-manager.conf \
		$(TARGET_DIR)/usr/lib/tmpfiles.d/haos-manager.conf
	mkdir -p $(TARGET_DIR)/usr/lib/systemd/system/multi-user.target.wants \
		$(TARGET_DIR)/usr/lib/systemd/system/sockets.target.wants \
		$(TARGET_DIR)/usr/lib/systemd/system/haos-bind.target.wants
	$(INSTALL) -D -m 0644 $(@D)/systemd/dropbear.service.d/10-haos-manager.conf \
		$(TARGET_DIR)/usr/lib/systemd/system/dropbear.service.d/10-haos-manager.conf
	for unit in $(@D)/systemd/*; do \
		$(INSTALL) -D -m 0644 $$unit $(TARGET_DIR)/usr/lib/systemd/system/; \
	done
	ln -sf ../haos-manager-docker-conf.service \
		$(TARGET_DIR)/usr/lib/systemd/system/haos-bind.target.wants/haos-manager-docker-conf.service
	ln -sf ../etc-docker-daemon.json.mount \
		$(TARGET_DIR)/usr/lib/systemd/system/haos-bind.target.wants/etc-docker-daemon.json.mount
	ln -sf ../haos-manager-broker.service \
		$(TARGET_DIR)/usr/lib/systemd/system/multi-user.target.wants/haos-manager-broker.service
	ln -sf ../haos-manager-metrics.service \
		$(TARGET_DIR)/usr/lib/systemd/system/multi-user.target.wants/haos-manager-metrics.service
	ln -sf ../haos-manager-restore.service \
		$(TARGET_DIR)/usr/lib/systemd/system/multi-user.target.wants/haos-manager-restore.service
	ln -sf ../haos-manager.socket \
		$(TARGET_DIR)/usr/lib/systemd/system/sockets.target.wants/haos-manager.socket
endef

$(eval $(generic-package))
