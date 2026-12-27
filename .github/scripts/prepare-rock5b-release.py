import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rock5b_versions import (distribution_version, official_version, parse_revision,
                            release_tag, validate_minimum_version)


OTA_INDEX = "rock5b-ota.json"


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def ota_index(images, upstream_ref, revision, minimum_version):
    version = distribution_version(upstream_ref, revision)
    minimum_version = validate_minimum_version(minimum_version, version)
    name = f"haos_rock5b-{version}.raucb"
    bundle = images / name
    if bundle.is_symlink() or not bundle.is_file() or not bundle.stat().st_size:
        raise ValueError(f"Missing or unsafe release artifact: {name}")
    return {"schema": 1, "channel": "stable", "board": "rock5b", "compatible": "haos-rock5b",
            "version": version, "upstream_ref": upstream_ref, "revision": parse_revision(revision),
            "release_tag": release_tag(upstream_ref, revision), "minimum_version": minimum_version,
            "source_major": official_version(upstream_ref)[0],
            "bundle": {"name": name, "size": bundle.stat().st_size, "sha256": digest(bundle)}}


def prepare(images, basename, run_id, attempt, *, upstream_ref=None, revision=None, minimum_version=None):
    if not re.fullmatch(r"haos_rock5b-[A-Za-z0-9][A-Za-z0-9._-]*", basename):
        raise ValueError("Invalid Rock 5B image basename")
    if not all(re.fullmatch(r"[0-9]+", value) for value in (run_id, attempt)):
        raise ValueError("Invalid build identifier")
    images = Path(images)
    names = [f"{basename}.img.xz", f"{basename}.raucb", "build-info.txt"]
    for name in names:
        path = images / name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or unsafe release artifact: {name}")
    context = (upstream_ref, revision, minimum_version)
    stable = any(value is not None for value in context)
    index = None
    index_path = images / OTA_INDEX
    if stable:
        if any(value is None for value in context):
            raise ValueError("Stable publication requires upstream ref, revision and minimum version")
        if basename != f"haos_rock5b-{distribution_version(upstream_ref, revision)}":
            raise ValueError("Stable image basename does not match upstream ref and revision")
        index = ota_index(images, upstream_ref, revision, minimum_version)
    if index_path.is_symlink() or index_path.exists():
        raise ValueError("Refusing an existing OTA index; dev releases must not contain an index")
    sums_path = images / "SHA256SUMS.rock5b"
    if sums_path.is_symlink() or (sums_path.exists() and not sums_path.is_file()):
        raise ValueError("Unsafe release checksum file")
    channel = images / "channel"
    channel.mkdir()
    suffix = f"{run_id}.{attempt}"
    outputs = {"channel_image": f"{basename}-{suffix}.img.xz",
               "channel_bundle": f"{basename}-{suffix}.raucb",
               "channel_info": f"build-info.{suffix}.txt",
               "channel_sums": f"SHA256SUMS.rock5b.{suffix}"}
    original = []
    rolling = []
    for source, target in zip(names, list(outputs.values())[:3]):
        shutil.copyfile(images / source, channel / target)
        (channel / target).chmod(0o644)
        checksum = digest(channel / target)
        if checksum != digest(images / source):
            raise ValueError(f"Release artifact changed during copying: {source}")
        original.append(f"{checksum}  {source}\n")
        rolling.append(f"{checksum}  {target}\n")
    if stable:
        # Keep the rolling manifest unchanged; only the stable release carries the index.
        if ota_index(images, upstream_ref, revision, minimum_version) != index:
            raise ValueError("Stable bundle changed during release preparation")
        with index_path.open("x") as stream:
            stream.write(json.dumps(index, indent=2) + "\n")
        if (json.loads(index_path.read_text()) != index
                or ota_index(images, upstream_ref, revision, minimum_version) != index):
            raise ValueError("Stable OTA index does not match the versioned bundle")
        original.append(f"{digest(index_path)}  {OTA_INDEX}\n")
    sums_path.write_text("".join(original))
    (channel / outputs["channel_sums"]).write_text("".join(rolling))
    return outputs


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser(description="Prepare signed Rock 5B release assets")
        parser.add_argument("images")
        parser.add_argument("basename")
        parser.add_argument("run_id")
        parser.add_argument("attempt")
        parser.add_argument("--upstream-ref")
        parser.add_argument("--revision")
        parser.add_argument("--minimum-version")
        args = parser.parse_args()
        result = prepare(args.images, args.basename, args.run_id, args.attempt,
                         upstream_ref=args.upstream_ref, revision=args.revision,
                         minimum_version=args.minimum_version)
        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a") as stream:
                for key, value in result.items():
                    stream.write(f"{key}={value}\n")
        print(json.dumps(result, indent=2))
    except (TypeError, OSError, ValueError) as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
