#!/usr/bin/env bash
set +x
set -euo pipefail

images=${1:?unsigned images directory required}
basename=${2:?image basename required}

python3 - "$images" "$basename" <<'PY'
import configparser
from pathlib import Path
import re
import sys

images = Path(sys.argv[1])
basename = sys.argv[2]
if not re.fullmatch(r"haos_rock5b-[A-Za-z0-9][A-Za-z0-9._-]*", basename):
    raise ValueError("Invalid Rock 5B image basename")
expected = {f"{basename}.img.xz", "build-info.txt", "rauc-keyring.pem",
            "rauc-intermediate.pem", "rauc-payload"}
if images.is_symlink() or {p.name for p in images.iterdir()} != expected:
    raise ValueError("Unexpected unsigned build artifacts")
payload = images / "rauc-payload"
files = {"manifest.raucm", "hook", "spl.img", "boot.vfat", "kernel.img", "rootfs.img"}
if payload.is_symlink() or not payload.is_dir() or {p.name for p in payload.iterdir()} != files:
    raise ValueError("Unexpected unsigned OTA payload")
for path in [p for p in images.iterdir() if p != payload] + list(payload.iterdir()):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Missing or unsafe signing input: {path.name}")
manifest = configparser.ConfigParser(interpolation=None)
manifest.read_string((payload / "manifest.raucm").read_text())
expected_manifest = {
    "update": {"compatible": "haos-rock5b", "version": basename.removeprefix("haos_rock5b-")},
    "bundle": {"format": "verity"},
    "hooks": {"filename": "hook", "hooks": "install-check"},
    "image.boot": {"filename": "boot.vfat", "hooks": "install"},
    "image.kernel": {"filename": "kernel.img"},
    "image.rootfs": {"filename": "rootfs.img"},
    "image.spl": {"filename": "spl.img", "hooks": "install"},
}
actual = {section: {key: value.rstrip(";") if key == "hooks" else value
                    for key, value in manifest[section].items()}
          for section in manifest.sections()}
if manifest.defaults() or actual != expected_manifest:
    raise ValueError("Unsigned OTA manifest does not match the Rock 5B signing policy")
PY

signing=$(mktemp -d "${RUNNER_TEMP:?}/rauc-signing.XXXXXX")
trap 'rm -rf "$signing"' EXIT
bash "$(dirname "${BASH_SOURCE[0]}")/prepare-rauc-signing.sh" "$signing"
unset RAUC_PRIVATE_KEY RAUC_CERTIFICATE
openssl verify -partial_chain -trusted "$images/rauc-keyring.pem" "$signing/cert.pem"
chmod 0755 "$images/rauc-payload/hook"
rauc --cert="$signing/cert.pem" --key="$signing/key.pem" \
    --intermediate="$images/rauc-intermediate.pem" --keyring="$images/rauc-keyring.pem" \
    bundle "$images/rauc-payload" "$images/$basename.raucb"
rauc --keyring="$signing/cert.pem" info "$images/$basename.raucb"
rauc --keyring="$images/rauc-keyring.pem" info "$images/$basename.raucb"
printf 'rauc_signer=%s\n' "$(rauc --version)" >> "$images/build-info.txt"
