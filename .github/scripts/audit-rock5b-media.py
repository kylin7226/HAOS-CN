import argparse
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import sys


COMPONENTS = (
    "H264_RKMPP_DECODER", "HEVC_RKMPP_DECODER", "VP9_RKMPP_DECODER",
    "AV1_RKMPP_DECODER", "H264_RKMPP_ENCODER", "HEVC_RKMPP_ENCODER", "MJPEG_RKMPP_ENCODER",
    "SCALE_RKRGA_FILTER", "VPP_RKRGA_FILTER",
)


def rooted_file(root, relative):
    root = root.resolve()
    pending = deque(Path(relative).parts)
    current = root
    links = 0
    while pending:
        part = pending.popleft()
        if part == "/":
            current = root
        elif part == "..":
            if current == root:
                raise ValueError(f"Path escapes rootfs: {relative}")
            current = current.parent
        elif part != ".":
            current = current / part
            if current.is_symlink():
                links += 1
                if links > 40:
                    raise ValueError(f"Symlink loop: {relative}")
                pending.extendleft(reversed(Path(os.readlink(current)).parts))
                current = current.parent
    if not current.is_file() or not current.stat().st_size:
        raise ValueError(f"Missing or empty artifact: {relative}")
    return current


def readelf(path, option):
    return subprocess.run(
        ["readelf", "--wide", option, str(path)], check=True,
        text=True, capture_output=True, env=dict(os.environ, LC_ALL="C"),
    ).stdout


def elf_info(path):
    header = readelf(path, "--file-header")
    if not re.search(r"Class:\s+ELF64\b", header) or not re.search(r"Machine:\s+AArch64\b", header):
        raise ValueError(f"Not an AArch64 ELF64 artifact: {path}")
    if not re.search(r"Type:\s+(?:DYN|EXEC)\b", header):
        raise ValueError(f"Not a linked executable or shared library: {path}")
    dynamic = readelf(path, "--dynamic")
    needed = re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", dynamic)
    soname = re.findall(r"\(SONAME\).*?\[([^\]]+)\]", dynamic)
    if re.search(r"\((?:RPATH|RUNPATH)\)", dynamic):
        raise ValueError(f"Unexpected embedded library search path: {path}")
    versions = readelf(path, "--version-info")
    definitions = set()
    requirements = {}
    section = None
    provider = None
    for line in versions.splitlines():
        if line.startswith("Version definition section"):
            section = "definitions"
        elif line.startswith("Version needs section"):
            section = "requirements"
        elif line.startswith("Version symbols section"):
            section = None
        match = re.search(r"File:\s+(\S+)", line)
        if section == "requirements" and match:
            provider = match[1]
            requirements.setdefault(provider, set())
        match = re.search(r"Name:\s+(\S+)", line)
        if match:
            if section == "definitions":
                definitions.add(match[1])
            elif section == "requirements" and provider:
                requirements[provider].add(match[1])
    interpreter = re.search(r"Requesting program interpreter:\s*([^\]]+)\]", readelf(path, "--program-headers"))
    return {
        "needed": needed, "soname": soname[0] if soname else None,
        "definitions": definitions, "requirements": requirements,
        "interpreter": interpreter[1].strip() if interpreter else None,
    }


def library(root, name):
    if "/" in name or name in ("", ".", ".."):
        raise ValueError(f"Invalid DT_NEEDED name: {name}")
    for directory in ("lib", "usr/lib", "lib64", "usr/lib64"):
        candidate = root / directory / name
        if candidate.exists() or candidate.is_symlink():
            return rooted_file(root, f"{directory}/{name}")
    raise ValueError(f"Unresolved target dependency: {name}")


def audit_elf_tree(root, entries):
    infos = {}
    pending = deque(rooted_file(root, name) for name in entries)
    while pending:
        path = pending.popleft()
        if path in infos:
            continue
        info = elf_info(path)
        infos[path] = info
        for name in info["needed"]:
            pending.append(library(root, name))
        if info["soname"]:
            if library(root, info["soname"]) != path:
                raise ValueError(f"SONAME does not resolve to installed library: {path}")
        if info["interpreter"]:
            pending.append(rooted_file(root, info["interpreter"]))
    for path, info in infos.items():
        for provider, required in info["requirements"].items():
            if provider not in info["needed"]:
                raise ValueError(f"{path.name}: version provider not in its DT_NEEDED: {provider}")
            target = library(root, provider)
            missing = required - infos[target]["definitions"]
            if missing:
                raise ValueError(f"{path.name}: {provider} lacks {', '.join(sorted(missing))}")
    return infos


def one_build(output, package):
    matches = sorted((output / "build").glob(f"{package}-*"))
    matches = [path for path in matches if path.is_dir()]
    if len(matches) != 1:
        raise ValueError(f"Expected one build directory for {package}, got {len(matches)}")
    return matches[0]


def check_components(ffmpeg):
    config = (ffmpeg / "config_components.h").read_text()
    for component in COMPONENTS:
        if not re.search(rf"^#define CONFIG_{component} 1$", config, re.M):
            raise ValueError(f"FFmpeg component missing: {component}")
    config = (ffmpeg / "config.h").read_text()
    for component in ("RKMPP", "RKRGA", "LIBDRM"):
        if not re.search(rf"^#define CONFIG_{component} 1$", config, re.M):
            raise ValueError(f"FFmpeg hardware integration missing: {component}")


def check_source_patches(builds):
    board = Path(__file__).resolve().parents[2] / "buildroot-external/board/radxa/rock5b/patches"
    applied = {}
    for package in ("ffmpeg-rockchip", "rockchip-mpp"):
        patches = sorted((board / package).glob("*.patch"))
        if not patches:
            raise ValueError(f"Missing Rock 5B source patches: {package}")
        for patch in reversed(patches):
            result = subprocess.run(
                ["git", "apply", "--reverse", "--check", "--whitespace=nowarn", str(patch)],
                cwd=builds[package], text=True, capture_output=True,
                # A parent checkout makes git apply silently ignore package-relative paths.
                env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(builds[package].resolve().parent)),
            )
            if result.returncode:
                raise ValueError(f"Source patch not present in {package}: {patch.name}: {result.stderr.strip()}")
        applied[package] = [patch.name for patch in patches]
    return applied


def check_kernel_config(output):
    configs = [path for path in (output / "build").glob("linux-*/.config")
               if not path.parent.name.startswith("linux-headers-")]
    if not configs:
        return "not configured; packages-only audit does not validate the kernel"
    if len(configs) != 1:
        raise ValueError(f"Expected one kernel configuration, got {len(configs)}")
    config = configs[0].read_text()
    for symbol in ("CONFIG_ROCKCHIP_MPP_SERVICE", "CONFIG_ROCKCHIP_MPP_VEPU2_JPEG"):
        if not re.search(rf"^{symbol}=y$", config, re.M):
            raise ValueError(f"Required JPEG kernel backend disabled: {symbol}")
    return "MPP service and VEPU2 JPEG enabled; runtime capability not validated"


def staging_root(output):
    # output/staging can be absent or point at the container's absolute /build path.
    roots = [path for path in (output / "host").glob("*/sysroot") if path.is_dir()]
    if len(roots) != 1:
        raise ValueError(f"Expected one target toolchain sysroot, got {len(roots)}")
    return roots[0].resolve()


def pc_version(root, name):
    text = rooted_file(root, f"usr/lib/pkgconfig/{name}.pc").read_text()
    matches = re.findall(r"^Version:\s*(\S+)\s*$", text, re.M)
    if len(matches) != 1:
        raise ValueError(f"Invalid pkg-config version: {name}")
    return matches[0]


def audit(output):
    output = output.resolve()
    packages = Path(__file__).resolve().parents[2] / "buildroot-external/package"
    revisions = {}
    builds = {}
    for name in ("ffmpeg-rockchip", "rockchip-mpp", "librga"):
        text = (packages / name / f"{name}.mk").read_text()
        symbol = name.upper().replace("-", "_") + "_VERSION"
        matches = re.findall(rf"^{symbol} = (\S+)$", text, re.M)
        if len(matches) != 1:
            raise ValueError(f"Expected one pinned version for {name}")
        revisions[name] = matches[0]
        builds[name] = one_build(output, name)
        if builds[name].name != f"{name}-{matches[0]}":
            raise ValueError(f"Build directory does not match pinned version: {builds[name].name}")
    check_components(builds["ffmpeg-rockchip"])
    source_patches = check_source_patches(builds)
    kernel_configuration = check_kernel_config(output)
    staging = staging_root(output)
    versions = {"rockchip_mpp": pc_version(staging, "rockchip_mpp"), "librga": pc_version(staging, "librga")}
    if versions != {"rockchip_mpp": "1.3.10", "librga": "1.10.6"}:
        raise ValueError(f"Unexpected staging library versions: {versions}")
    headers = [path for path in (builds["librga"] / "include").rglob("*") if path.is_file()]
    if not headers:
        raise ValueError("RGA source headers are missing")
    for source in headers:
        installed = rooted_file(staging, f"usr/include/rga/{source.relative_to(builds['librga'] / 'include')}")
        if source.read_bytes() != installed.read_bytes():
            raise ValueError(f"RGA staging header differs from source: {source.name}")
    rga_source = builds["librga"] / "libs/Linux/gcc-aarch64/librga.so"
    if rga_source.read_bytes() != rooted_file(staging, "usr/lib/librga.so").read_bytes():
        raise ValueError("RGA staging library differs from the pinned prebuilt library")
    for header in ("rk_mpi.h", "mpp_buffer.h", "mpp_frame.h", "rk_venc_cfg.h"):
        rooted_file(staging, f"usr/include/rockchip/{header}")
    infos = audit_elf_tree(output / "target", (
        "usr/bin/ffmpeg", "usr/bin/ffprobe", "usr/lib/librockchip_mpp.so", "usr/lib/librga.so",
    ))
    media = {
        "librockchip_mpp.so": (r"librockchip_mpp\.so\.1", {"libc.so.6"}),
        "librga.so": (r"librga\.so", {"libc.so.6", "libstdc++.so.6"}),
        "libavcodec.so": (r"libavcodec\.so\.[0-9]+", {"librockchip_mpp.so.1"}),
        "libavfilter.so": (r"libavfilter\.so\.[0-9]+", {"librga.so"}),
    }
    for name, (soname, dependencies) in media.items():
        stage_info = elf_info(rooted_file(staging, f"usr/lib/{name}"))
        if not re.fullmatch(soname, stage_info["soname"] or ""):
            raise ValueError(f"Unexpected staging SONAME for {name}: {stage_info['soname']}")
        target = library(output / "target", stage_info["soname"])
        if target not in infos or infos[target]["soname"] != stage_info["soname"]:
            raise ValueError(f"Target media library is missing or has a mismatched SONAME: {name}")
        for info in (stage_info, infos[target]):
            if not dependencies <= set(info["needed"]):
                raise ValueError(f"Required media dependency missing for {name}")
    # Buildroot strips target libraries, so compare code/data rather than whole ELF files.
    rga_target = rooted_file(output / "target", "usr/lib/librga.so")
    for section in (".text", ".rodata"):
        source_data = readelf(rga_source, f"--hex-dump={section}")
        if not source_data.strip() or source_data != readelf(rga_target, f"--hex-dump={section}"):
            raise ValueError(f"RGA target {section} differs from the pinned prebuilt library")
    return {
        "builds": {name: path.name for name, path in builds.items()},
        "source_revisions": revisions,
        "source_patches": source_patches,
        "kernel_configuration": kernel_configuration,
        "ffmpeg_release": (builds["ffmpeg-rockchip"] / "RELEASE").read_text().strip(),
        "pkg_config_versions": versions,
        "components": list(COMPONENTS),
        "target_elf": {
            str(path.relative_to((output / "target").resolve())): {
                "soname": info["soname"], "needed": info["needed"],
                "required_versions": {name: sorted(values) for name, values in info["requirements"].items()},
            } for path, info in sorted(infos.items())
        },
        "abi_validation": "ELF dependencies and version labels; runtime symbol resolution not executed",
        "hardware_validation": "not performed by this build audit",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(audit(args.output), indent=2, sort_keys=True))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
