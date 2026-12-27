from pathlib import Path
import sys


PREPARE_SIGNING = '''function prepare_rauc_signing() {
    local key="/build/key.pem"
    local cert="/build/cert.pem"

    if [ ! -f "${key}" ]; then
        echo "Generating a self-signed certificate for development"
        "${BR2_EXTERNAL_HAOS_PATH}"/scripts/generate-signing-key.sh "${cert}" "${key}"
    fi
}'''
PREPARE_SIGNING_DEV = r"""function prepare_rauc_signing() {
    if [ -f "${RAUC_KEY}" ] && [ -f "${RAUC_CERT}" ]; then
        return
    fi

    # Generate a key pair only when both default files are missing, so an existing key or certificate is never overwritten
    if [ "${RAUC_KEY}" != "${RAUC_KEY_DEFAULT}" ] || [ "${RAUC_CERT}" != "${RAUC_CERT_DEFAULT}" ] \
        || [ -e "${RAUC_KEY}" ] || [ -e "${RAUC_CERT}" ]; then
        echo "ERROR: RAUC signing key '${RAUC_KEY}' or certificate '${RAUC_CERT}' not found." >&2
        exit 1
    fi
    echo "Generating a self-signed certificate for development"
    "${BR2_EXTERNAL_HAOS_PATH}"/scripts/generate-signing-key.sh "${RAUC_CERT}" "${RAUC_KEY}"
}"""
CERTIFICATE_ONLY = '''function prepare_rauc_signing() {
    test -s /build/cert.pem || return 1
    if [ -e /build/key.pem ] || [ -L /build/key.pem ]; then
        echo "Private keys must not be present in the unsigned build tree" >&2
        return 1
    fi
}'''
RAUC_IMAGE = '''image "${IMAGE_NAME}.raucb" {
\tinclude("image-raucb-${BOOT_SPL_TYPE}.cfg")
}'''


def prepare(tree):
    tree = Path(tree)
    if (tree / "key.pem").exists() or (tree / "key.pem").is_symlink():
        raise ValueError("Unsigned build tree contains a private key")
    cert = tree / "cert.pem"
    if not cert.is_file() or not cert.stat().st_size:
        raise ValueError("Unsigned full builds require the persistent public certificate")
    external = tree / "buildroot-external"
    if (external / "board/radxa/rock5b/genimage.cfg").exists():
        raise ValueError("A board-specific genimage configuration needs an explicit signing review")
    signing = external / "scripts/rauc.sh"
    signing_content = signing.read_text()
    matches = [candidate for candidate in (PREPARE_SIGNING, PREPARE_SIGNING_DEV)
               if signing_content.count(candidate) == 1]
    if len(matches) != 1 or sum(signing_content.count(candidate)
                               for candidate in (PREPARE_SIGNING, PREPARE_SIGNING_DEV)) != 1:
        raise ValueError(f"Upstream signing interface changed: {signing.name}")
    replacements = [(signing, matches[0], CERTIFICATE_ONLY),
                    (external / "genimage/genimage.cfg", RAUC_IMAGE, "")]
    changes = []
    for path, old, new in replacements:
        content = path.read_text()
        if content.count(old) != 1:
            raise ValueError(f"Upstream signing interface changed: {path.name}")
        changes.append((path, content.replace(old, new)))
    for path, content in changes:
        path.write_text(content)


if __name__ == "__main__":
    try:
        prepare(sys.argv[1])
        print("Prepared certificate-only build; OTA signing is deferred to a separate runner")
    except (IndexError, OSError, ValueError) as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
