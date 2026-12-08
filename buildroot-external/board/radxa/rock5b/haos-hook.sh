#!/bin/bash
# shellcheck disable=SC2155

function haos_pre_image() {
    local BOOT_DATA="$(path_boot_dir)"

    cp "${BINARIES_DIR}/boot.scr" "${BOOT_DATA}/boot.scr"
    cp "${BINARIES_DIR}"/*.dtb "${BOOT_DATA}/"

    cp "${BOARD_DIR}/boot-env.txt" "${BOOT_DATA}/haos-config.txt"
    cp "${BOARD_DIR}/cmdline.txt" "${BOOT_DATA}/cmdline.txt"
}


function haos_post_image() {
    if [ "${HAOS_DEFER_RAUC_SIGNING:-0}" = 1 ]; then
        test "${BOOT_SPL}" = true
        local payload="${BINARIES_DIR}/rauc-payload"
        mkdir -p "${payload}"
        printf '%s\n' "${RAUC_MANIFEST}" > "${payload}/manifest.raucm"
        install -m 0755 "${BR2_EXTERNAL_HAOS_PATH}/ota/rauc-hook" "${payload}/hook"
        cp "${BINARIES_DIR}/spl.img" "${BINARIES_DIR}/boot.vfat" \
           "${BINARIES_DIR}/kernel.img" "${payload}/"
        cp "${SYSTEM_IMAGE}" "${payload}/rootfs.img"
        cp "${TARGET_DIR}/etc/rauc/keyring.pem" "${BINARIES_DIR}/rauc-keyring.pem"
        cp "${BR2_EXTERNAL_HAOS_PATH}/ota/rel-ca-xsign-oldroot.cert.pem" \
           "${BINARIES_DIR}/rauc-intermediate.pem"
    fi
    convert_disk_image_xz
}

