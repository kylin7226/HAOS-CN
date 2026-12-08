import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rock5b_versions import distribution_version, official_version, parse_revision, release_tag


UPSTREAM = "home-assistant/operating-system"
BOARD_META = Path(__file__).resolve().parents[2] / "buildroot-external/board/radxa/rock5b/meta"


def read_revision(meta):
    """Read a literal key/value, never execute board metadata as shell code."""
    values = {}
    for line in Path(meta).read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"\s*([A-Z][A-Z0-9_]*)=(.*)", line)
        if not match or match[1] in values:
            raise ValueError("Invalid or duplicate board metadata assignment")
        fields = shlex.split(match[2], comments=True)
        if len(fields) != 1:
            raise ValueError("Board metadata must contain literal key/value assignments")
        values[match[1]] = fields[0]
    return parse_revision(values["ROCK5B_REVISION"])


def publication_allowed(repository, upstream_ref, revision):
    version = distribution_version(upstream_ref, revision)
    tag = release_tag(upstream_ref, revision)
    expected = {f"haos_rock5b-{version}.img.xz", f"haos_rock5b-{version}.raucb",
                "SHA256SUMS.rock5b", "build-info.txt", "rock5b-ota.json"}
    releases = api(f"repos/{repository}/releases", "--paginate", "--jq", ".[] | @json")
    allowed = True
    found = False
    for line in releases.splitlines():
        existing = json.loads(line)
        if not isinstance(existing, dict) or not isinstance(existing.get("tag_name"), str):
            raise ValueError("Invalid release listing")
        if existing["tag_name"] != tag:
            continue
        if found:
            raise ValueError("Duplicate versioned release in listing")
        found = True
        if (type(existing.get("draft")) is not bool or type(existing.get("prerelease")) is not bool
                or not isinstance(existing.get("assets"), list)):
            raise ValueError("Invalid versioned release metadata")
        uploaded = set()
        for asset in existing["assets"]:
            if (not isinstance(asset, dict) or not isinstance(asset.get("name"), str)
                    or not isinstance(asset.get("state"), str) or type(asset.get("size")) is not int
                    or asset["size"] < 0):
                raise ValueError("Invalid release asset metadata")
            if asset["state"] == "uploaded" and asset["size"] > 0:
                uploaded.add(asset["name"])
        if not existing["draft"] and not existing["prerelease"] and expected <= uploaded:
            allowed = False
        elif existing["assets"]:
            raise ValueError("Incomplete versioned release contains retained assets; explicit recovery is required, refusing to overwrite")
    return allowed


def api(path, *args):
    result = subprocess.run(["gh", "api", path, *args], text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"GitHub API request failed for {path}: {result.stderr.strip()}")
    return result.stdout


def resolve(repository, requested, revision):
    revision = parse_revision(revision)
    if not isinstance(requested, str):
        raise ValueError("Requested upstream ref must be a string")
    if requested:
        official_version(requested)
    endpoint = f"tags/{requested}" if requested else "latest"
    release = json.loads(api(f"repos/{UPSTREAM}/releases/{endpoint}"))
    if not isinstance(release, dict):
        raise ValueError("Invalid upstream release metadata")
    version = release["tag_name"]
    official_version(version)
    if (release.get("draft") is not False or release.get("prerelease") is not False
            or (requested and version != requested)):
        raise ValueError("Upstream release is not a published stable version")
    commit_data = json.loads(api(f"repos/{UPSTREAM}/commits/{version}"))
    commit = commit_data.get("sha") if isinstance(commit_data, dict) else None
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Invalid upstream commit SHA")
    allowed = publication_allowed(repository, version, revision)
    return {"upstream_ref": version, "upstream_sha": commit,
            "release_tag": release_tag(version, revision),
            "distribution_version": distribution_version(version, revision),
            "revision": str(revision), "build": str(allowed).lower()}


def main():
    parser = argparse.ArgumentParser(description="Resolve an official stable HAOS release for Rock 5B")
    parser.add_argument("--publish-check", action="store_true")
    parser.add_argument("--board-meta", type=Path, default=BOARD_META)
    args = parser.parse_args()
    if args.publish_check:
        allowed = publication_allowed(os.environ["GITHUB_REPOSITORY"], os.environ["UPSTREAM_REF"],
                                      os.environ["ROCK5B_REVISION"])
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"publish={str(allowed).lower()}\n")
        print("Versioned release is empty or absent" if allowed else "Keep the completed versioned release unchanged")
        return
    revision = read_revision(args.board_meta)
    result = resolve(os.environ["GITHUB_REPOSITORY"], os.environ.get("UPSTREAM_REF", ""), revision)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        for key, value in result.items():
            output.write(f"{key}={value}\n")
    message = (f"Build Rock 5B from official HAOS {result['upstream_ref']}"
               if result["build"] == "true" else f"Skip: {result['release_tag']} already has all artifacts")
    print(message)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as summary:
        summary.write(message + "\n")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, RuntimeError) as error:
        message = str(error).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error::{message}", file=sys.stderr)
        sys.exit(1)
