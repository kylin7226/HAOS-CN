import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def prepare(images, basename, run_id, attempt):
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
    (images / "SHA256SUMS.rock5b").write_text("".join(original))
    (channel / outputs["channel_sums"]).write_text("".join(rolling))
    return outputs


if __name__ == "__main__":
    try:
        result = prepare(*sys.argv[1:])
        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a") as stream:
                for key, value in result.items():
                    stream.write(f"{key}={value}\n")
        print(json.dumps(result, indent=2))
    except (TypeError, OSError, ValueError) as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
