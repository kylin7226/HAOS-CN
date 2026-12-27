#!/usr/bin/env python3
import argparse
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import re
import stat
import struct

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_MODULES = {
    "__init__.py", "__main__.py", "auth.py", "broker.py", "cli.py",
    "containers.py", "demo.py", "files.py", "hardware.py", "host.py", "metrics.py",
    "operations.py", "protocol.py", "ssh.py", "ssh_keys.py", "ssh_live.py", "tasks.py", "terminal.py", "webapi.py",
}
REQUIRED_UNITS = {
    "haos-manager.service", "haos-manager.socket", "haos-manager-broker.service",
    "haos-manager-metrics.service", "haos-manager-restore.service",
    "haos-manager-docker-conf.service", "etc-docker-daemon.json.mount",
}
PYTHON_VERSIONS = {
    "aiohttp": "3.14.5", "aiohappyeyeballs": "2.6.1", "aiosignal": "1.4.0",
    "attrs": "25.3.0", "frozenlist": "1.8.0", "idna": "3.10",
    "multidict": "6.7.0", "propcache": "0.4.1", "typing_extensions": "4.12.2",
    "yarl": "1.25.1",
}
PYTHON_EXTENSION_SUFFIX = ".cpython-312-aarch64-linux-gnu.so"
NATIVE_MODULES = {
    "aiohttp": {"aiohttp/_http_parser", "aiohttp/_http_writer", "aiohttp/_websocket/mask", "aiohttp/_websocket/reader_c"},
    "frozenlist": {"frozenlist/_frozenlist"}, "multidict": {"multidict/_multidict"},
    "propcache": {"propcache/_helpers_c"}, "yarl": {"yarl/_quoting_c"},
}
VENDOR_ASSETS = {
    "@xterm/xterm": ("6.0.0", "xterm", {"xterm.js", "xterm.mjs", "xterm.js.map", "xterm.mjs.map", "xterm.css"}),
    "@xterm/addon-fit": ("0.11.0", "addon-fit", {"addon-fit.js", "addon-fit.mjs", "addon-fit.js.map", "addon-fit.mjs.map"}),
    "tweetnacl": ("1.0.3", "tweetnacl", {"nacl-fast.min.js"}),
}


def checked_path(root, relative):
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"不安全的管理器路径: {relative}")
    for ancestor in (root, *root.parents):
        if ancestor.is_symlink():
            raise ValueError(f"管理器路径不得为符号链接: {ancestor}")
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(f"管理器路径不得为符号链接: {path}")
    return path


def file_bytes(root, relative, executable=False):
    path = checked_path(root, relative)
    try:
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode) or executable and not mode & 0o111:
            raise ValueError(f"管理器文件类型或执行权限无效: {path}")
        return path.read_bytes()
    except OSError as error:
        raise ValueError(f"管理器文件缺失或不可读: {path}") from error


def matching_file(source_root, target, relative, destination=None, executable=False):
    source = file_bytes(source_root, relative, executable)
    if source != file_bytes(target, destination or relative, executable):
        raise ValueError(f"管理器文件不匹配: {relative}")


def aarch64_elf(data, name, extension=False):
    if (len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01"
            or struct.unpack_from("<H", data, 18)[0] != 183
            or struct.unpack_from("<H", data, 16)[0] not in ((3,) if extension else (2, 3))
            or struct.unpack_from("<I", data, 20)[0] != 1
            or struct.unpack_from("<H", data, 52)[0] != 64):
        raise ValueError(f"必须为 AArch64 ELF: {name}")
    offset = struct.unpack_from("<Q", data, 32)[0]
    size, count = struct.unpack_from("<HH", data, 54)
    if (not count or count == 0xffff or size != 56 or offset < 64
            or offset > len(data) or count > (len(data) - offset) // size):
        raise ValueError(f"ELF program header 越界或截断: {name}")
    types = []
    for index in range(count):
        kind, _, start, _, _, length, memory, _ = struct.unpack_from("<IIQQQQQQ", data, offset + index * size)
        if start > len(data) or length > len(data) - start or kind == 1 and memory < length:
            raise ValueError(f"ELF segment 越界或截断: {name}")
        types.append(kind)
    return types


def normalize(name):
    return re.sub(r"[-_.]+", "_", name).lower()


def audit_python(target, lock):
    packages = lock.get("packages", [])
    expected = {item["name"]: item["version"] for item in packages}
    if (len(packages) != 10 or expected != PYTHON_VERSIONS
            or lock.get("install_directory") != "/usr/lib/haos-manager-python"
            or lock.get("environment", {}).get("python_full_version") != "3.12.15"
            or lock.get("environment", {}).get("platform_machine") != "aarch64"):
        raise ValueError("私有 Python 固定依赖锁不完整")
    private = checked_path(target, "usr/lib/haos-manager-python")
    if not private.is_dir():
        raise ValueError("私有 Python 目录缺失")
    for path in private.rglob("*"):
        checked_path(private, path.relative_to(private))
    installed = {}
    for directory in private.glob("*.dist-info"):
        metadata = BytesParser().parsebytes(file_bytes(private, directory.relative_to(private) / "METADATA"))
        names, versions = metadata.get_all("Name", []), metadata.get_all("Version", [])
        if len(names) != 1 or len(versions) != 1:
            raise ValueError("私有 Python 元信息无效")
        name, version = normalize(names[0]), versions[0]
        if name in installed or directory.name != f"{name}-{version}.dist-info":
            raise ValueError("私有 Python 元信息重复或路径版本不符")
        installed[name] = version
    if installed != expected:
        raise ValueError("私有 Python 运行包缺失或版本不符")
    for item in packages:
        name = item["name"]
        modules = item.get("native_modules", [])
        if len(modules) != len(set(modules)) or set(modules) != NATIVE_MODULES.get(name, set()):
            raise ValueError(f"私有 Python 原生扩展清单不完整: {name}")
        entries = ["typing_extensions.py"] if name == "typing_extensions" else [f"{name}/__init__.py"]
        if name == "attrs":
            entries.append("attr/__init__.py")
        for entry in entries:
            if not file_bytes(private, entry):
                raise ValueError(f"私有 Python 运行模块为空: {entry}")
        for module in modules:
            path = Path(module)
            candidates = list((private / path.parent).glob(path.name + ".*.so"))
            if len(candidates) != 1 or candidates[0].name != path.name + PYTHON_EXTENSION_SUFFIX:
                raise ValueError(f"缺少唯一 cpython-312 原生扩展: {module}")
            aarch64_elf(file_bytes(private, candidates[0].relative_to(private)), module, extension=True)
    for path in private.rglob("*.so"):
        if not path.name.endswith(PYTHON_EXTENSION_SUFFIX):
            raise ValueError(f"私有 Python 扩展 ABI 无效: {path.name}")
        aarch64_elf(file_bytes(private, path.relative_to(private)), path.name, extension=True)
    global_names = set(expected) | {"attr"}
    for relative in ("usr/lib", "usr/local/lib"):
        library = checked_path(target, relative)
        for directory in library.glob("python*"):
            checked_path(library, directory.name)
            for scheme in ("site-packages", "dist-packages"):
                site = checked_path(directory, scheme)
                if not site.exists():
                    continue
                for path in site.iterdir():
                    if any(re.match(re.escape(name) + r"(?:$|_)", normalize(path.name)) for name in global_names):
                        raise ValueError(f"管理器依赖污染了全局 Python: {path.name}")


def audit_vendor(target, lock):
    packages = lock.get("packages", [])
    if (len(packages) != len(VENDOR_ASSETS) or {item["name"] for item in packages} != set(VENDOR_ASSETS)
            or lock.get("install_directory") != "/usr/share/haos-manager/vendor"):
        raise ValueError("本地终端资源锁不完整")
    vendor = checked_path(target, "usr/share/haos-manager/vendor")
    if not vendor.is_dir():
        raise ValueError("本地终端资源目录缺失")
    expected_files = set()
    for item in packages:
        version, prefix, assets = VENDOR_ASSETS[item["name"]]
        hashes = item.get("asset_sha256", {})
        licenses = item.get("license_files", {})
        if (item["version"] != version or len(item.get("assets", [])) != len(assets)
                or set(item.get("assets", [])) != assets or set(hashes) != assets or set(licenses) != {"LICENSE"}):
            raise ValueError("本地终端资源摘要清单不完整")
        files = {**hashes, f"licenses/{prefix}-LICENSE": licenses["LICENSE"]}
        expected_files.update(files)
        for name, expected in files.items():
            data = file_bytes(target, Path("usr/share/haos-manager/vendor") / name)
            if not data or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"本地终端资源摘要不符: {name}")
    for path in vendor.rglob("*"):
        relative = path.relative_to(vendor)
        checked_path(vendor, relative)
        if path.is_symlink() or path.is_dir() and relative.as_posix() != "licenses" or path.is_file() and relative.as_posix() not in expected_files:
            raise ValueError(f"本地终端资源目录包含未登记条目: {relative}")
        if not path.is_dir() and not path.is_file():
            raise ValueError(f"本地终端资源条目类型无效: {relative}")


def users_table_entries(users_table):
    if users_table is None:
        return []
    users_table = Path(users_table).absolute()
    data = file_bytes(users_table.parent, users_table.name).decode()
    entries = []
    for line in data.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.split(maxsplit=8)
        if len(fields) != 9:
            raise ValueError("Buildroot 用户表字段无效")
        entries.append(fields)
    return entries


def audit_manager_users_table(users_table):
    entries = [fields for fields in users_table_entries(users_table) if fields[0] == "haos-manager"]
    if len(entries) != 1:
        raise ValueError("管理网页专用非 root 用户无效")
    _, uid, group, gid, password, home, shell, _, _ = entries[0]
    valid_uid = uid == "-1" or uid.isdigit() and int(uid) != 0
    valid_gid = gid == "-1" or gid.isdigit() and int(gid) != 0
    if not (valid_uid and group == "haos-manager" and valid_gid
            and password.startswith(("*", "!")) and shell in ("/sbin/nologin", "/usr/sbin/nologin")
            and (home == "-" or home.startswith("/"))):
        raise ValueError("管理网页专用非 root 用户无效")


MANAGER_RESIDUE = (
    "usr/lib/haos-manager",
    "usr/lib/haos-manager-python",
    "usr/share/haos-manager",
    "usr/sbin/haos-manager",
    "usr/lib/tmpfiles.d/haos-manager.conf",
    "usr/lib/systemd/system/etc-docker-daemon.json.mount",
    "usr/lib/systemd/system/haos-bind.target.wants/etc-docker-daemon.json.mount",
    "usr/lib/systemd/system/haos-bind.target.wants/haos-manager-docker-conf.service",
    "usr/lib/systemd/system/dropbear.service.d/10-haos-manager.conf",
    "usr/bin/rkmon-export",
    "mnt/data/haos-manager",
)


def audit_disabled(target, users_table):
    # Option deselected: the rootfs must be byte-for-byte free of the add-on,
    # including its private dependencies, exporter, user and enabled units.
    for relative in MANAGER_RESIDUE:
        path = checked_path(target, relative)
        if path.exists():
            raise ValueError(f"管理器选项关闭时不得残留: {relative}")
    units = target / "usr/lib/systemd/system"
    if units.is_dir():
        for path in units.rglob("haos-manager*"):
            raise ValueError(f"管理器选项关闭时不得残留: {path.relative_to(target)}")
    for name in ("etc/passwd", "etc/shadow"):
        path = checked_path(target, name)
        if path.exists() and any(line.startswith("haos-manager:") for line in path.read_text().splitlines()):
            raise ValueError("管理器选项关闭时不得保留专用用户")
    if any(fields[0] == "haos-manager" for fields in users_table_entries(users_table)):
        raise ValueError("管理器选项关闭时不得保留专用用户")
    return {"manager": "disabled", "residue": "none"}


def audit(target, users_table=None):
    target = Path(target).absolute()
    users_table = Path(users_table).absolute() if users_table is not None else None
    package = ROOT / "buildroot-external/package/haos-rock5b-manager"
    overlay = ROOT / "buildroot-external/board/radxa/rock5b/rootfs-overlay"
    # The manager is an opt-in add-on: the unconditional board overlay must
    # never carry its units, launcher or tmpfiles, or a deselected build
    # would still enable broken services at boot.
    for path in overlay.rglob("*haos-manager*"):
        raise ValueError(f"板级 overlay 不得携带管理器外挂文件: {path}")
    if (overlay / "usr/sbin/haos-manager").exists():
        raise ValueError("板级 overlay 不得携带管理器初始化命令")
    if not checked_path(target, "usr/lib/haos-manager/haos_manager").is_dir():
        return audit_disabled(target, users_table)
    sources = checked_path(package, "src/haos_manager")
    modules = {source.name for source in sources.glob("*.py")}
    if not REQUIRED_MODULES <= modules:
        raise ValueError("管理器源模块必要清单不完整")
    for name in sorted(modules):
        matching_file(package, target, f"src/haos_manager/{name}", f"usr/lib/haos-manager/haos_manager/{name}")
    matching_file(package, target, "sbin/haos-manager", "usr/sbin/haos-manager", executable=True)
    matching_file(package, target, "tmpfiles.d/haos-manager.conf", "usr/lib/tmpfiles.d/haos-manager.conf")
    for name in ("index.html", "app.js", "keygen.js", "style.css", "favicon.svg",
                 "terminal.html", "terminal.js", "terminal.css", "terminal-client.js"):
        matching_file(package, target, f"assets/{name}", f"usr/share/haos-manager/{name}")
    scripts = file_bytes(package, "assets/app.js").decode()
    keygen = file_bytes(package, "assets/keygen.js").decode()
    terminal_page = file_bytes(package, "assets/terminal.html").decode()
    terminal_js = file_bytes(package, "assets/terminal.js").decode()
    terminal_client = file_bytes(package, "assets/terminal-client.js").decode()
    html = file_bytes(package, "assets/index.html").decode()
    styles = file_bytes(package, "assets/style.css").decode()
    terminal_styles = file_bytes(package, "assets/terminal.css").decode()
    for page in (html, terminal_page):
        if (re.search(r"(?:src|href)\s*=\s*[\"']\s*(?:https?:)?//", page, re.I)
                or re.search(r"\bon[a-z]+\s*=", page, re.I)
                or re.search(r"<\s*script(?![^>]*\bsrc\s*=)[^>]*>", page, re.I)
                or re.search(r"<\s*style\b|\bstyle\s*=|javascript\s*:", page, re.I)):
            raise ValueError("管理网页存在外部资源、内联脚本或内联事件")
    for name, code in (("app.js", scripts), ("keygen.js", keygen), ("terminal.js", terminal_js), ("terminal-client.js", terminal_client)):
        if (re.search(r"(?:^|[^\w$])(?:eval|Function)\s*\(", code)
                or re.search(r"\b(?:innerHTML|outerHTML|insertAdjacentHTML)\b", code)
                or re.search(r"document\s*\.\s*write(?:ln)?\s*\(", code)
                or re.search(r"document\s*\.\s*createElement\s*\(\s*[\"'](?:script|iframe|object|embed)[\"']", code, re.I)
                or re.search(r"(?:setTimeout|setInterval)\s*\(\s*[\"']", code)
                or re.search(r"\bimport\s*\(", code)):
            raise ValueError(f"管理脚本 {name} 存在动态执行或危险 DOM 写入")
    for style in (styles, terminal_styles):
        if re.search(r"@import\b|url\s*\([^)]*(?:https?:)?//|url\s*\([^)]*data:", style, re.I):
            raise ValueError("管理样式存在外部资源引用")
    units = checked_path(package, "systemd")
    names = {source.name for source in units.iterdir() if source.is_file()}
    if not REQUIRED_UNITS <= names:
        raise ValueError("管理器服务必要清单不完整")
    for name in sorted(names):
        matching_file(package, target, f"systemd/{name}", f"usr/lib/systemd/system/{name}")
    matching_file(package, target, "systemd/dropbear.service.d/10-haos-manager.conf",
                 "usr/lib/systemd/system/dropbear.service.d/10-haos-manager.conf")
    dropin = checked_path(target, "usr/lib/systemd/system/dropbear.service.d/10-haos-manager.conf").read_text()
    for line in ("ConditionFileNotEmpty=!/mnt/data/haos-manager/ssh-disabled", "RequiresMountsFor=/mnt/data",
                 "After=mnt-data.mount"):
        if line not in dropin:
            raise ValueError("dropbear 开机策略 drop-in 缺少停用标记条件或数据分区挂载顺序")
    ssh_live = checked_path(target, "usr/lib/haos-manager/haos_manager/ssh_live.py").read_text()
    marker = re.search(r'^DISABLED_MARKER = Path\("([^"]+)"\)', ssh_live, re.M)
    if not marker or marker.group(1) != "/mnt/data/haos-manager/ssh-disabled":
        raise ValueError("SSH 停用标记必须位于持久数据分区")
    for name in ("broker", "metrics", "restore"):
        parent = checked_path(target, "usr/lib/systemd/system/multi-user.target.wants")
        path = parent / f"haos-manager-{name}.service"
        if not path.is_symlink() or path.readlink() != Path(f"../haos-manager-{name}.service"):
            raise ValueError("管理器服务启用链接无效")
    socket_link = checked_path(target, "usr/lib/systemd/system/sockets.target.wants") / "haos-manager.socket"
    if not socket_link.is_symlink() or socket_link.readlink() != Path("../haos-manager.socket"):
        raise ValueError("管理器监听启用链接无效")
    for name in ("haos-manager-docker-conf.service", "etc-docker-daemon.json.mount"):
        path = checked_path(target, "usr/lib/systemd/system/haos-bind.target.wants") / name
        if not path.is_symlink() or path.readlink() != Path(f"../{name}"):
            raise ValueError("Docker 配置持久化挂载启用链接无效")
    # Buildroot deletes the fakeroot copy after packaging; its users table remains.
    if users_table is not None:
        audit_manager_users_table(users_table)
    else:
        users = file_bytes(target, "etc/passwd").decode().splitlines()
        entries = [line.split(":") for line in users if line.startswith("haos-manager:")]
        if len(entries) != 1 or len(entries[0]) != 7 or not entries[0][2].isdigit() or int(entries[0][2]) == 0 or entries[0][-1] not in ("/sbin/nologin", "/usr/sbin/nologin"):
            raise ValueError("管理网页专用非 root 用户无效")
        shadow = file_bytes(target, "etc/shadow").decode().splitlines()
        locked = [line.split(":")[1] for line in shadow if line.startswith("haos-manager:")]
        if len(locked) != 1 or not locked[0].startswith(("*", "!")):
            raise ValueError("管理网页系统用户未锁定")
    for name in ("mnt/data/haos-manager/private/admin.json", "mnt/data/haos-manager/web/config.json"):
        if checked_path(target, name).exists():
            raise ValueError("镜像不得携带管理器初始化状态")
    data = file_bytes(target, "usr/bin/rkmon-export", executable=True)
    if 3 in aarch64_elf(data, "rkmon-export"):
        raise ValueError("指标 exporter 不得依赖动态解释器")
    locks = {}
    dependencies = ROOT / "buildroot-external/package/haos-manager-deps"
    for name in ("python.lock.json", "build.lock.json", "assets.lock.json"):
        matching_file(dependencies, target, name, f"usr/share/haos-manager/dependencies/{name}")
        locks[name] = json.loads(file_bytes(dependencies, name))
    audit_python(target, locks["python.lock.json"])
    audit_vendor(target, locks["assets.lock.json"])
    return {"manager": "0.1.0", "aiohttp": "3.14.5", "exporter_sha256": hashlib.sha256(data).hexdigest(), "arm64_runtime_import": "requires native board verification", "hardware": "not board verified"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    parser.add_argument("users_table", type=Path, nargs="?")
    args = parser.parse_args()
    print(json.dumps(audit(args.target, args.users_table), ensure_ascii=False))


if __name__ == "__main__":
    main()
