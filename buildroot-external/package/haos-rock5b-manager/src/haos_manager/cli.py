import argparse
import asyncio
import getpass
import importlib
import importlib.metadata
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import socket
import subprocess
import sys

from .auth import atomic_json, password_record, private_json, verify_password

ROOT = Path("/mnt/data/haos-manager")


def dependencies():
    if sys.version_info[:3] != (3, 12, 15) or os.uname().machine != "aarch64":
        raise ValueError("需要已验证的 Python 3.12.15 / AArch64 运行环境")
    prefix = Path("/usr/lib/haos-manager-python")
    lock = json.loads(Path("/usr/share/haos-manager/dependencies/python.lock.json").read_text())
    expected = {item["name"]: item["version"] for item in lock["packages"]}
    normalize = lambda name: name.lower().replace("-", "_")
    installed = {normalize(item.metadata["Name"]): item.version for item in importlib.metadata.distributions(path=[str(prefix)])}
    if installed != {normalize(name): version for name, version in expected.items()} or expected.get("aiohttp") != "3.14.5":
        raise ValueError("私有网络依赖集合或固定版本不符")
    for item in lock["packages"]:
        for name in [normalize(item["name"]), *[name.replace("/", ".") for name in item.get("native_modules", [])]]:
            module = importlib.import_module(name)
            path = Path(module.__file__).resolve()
            if not path.is_relative_to(prefix):
                raise ValueError("网络依赖未从私有路径加载")
            if name != normalize(item["name"]):
                with path.open("rb") as stream:
                    header = stream.read(64)
                if path.suffix != ".so" or len(header) != 64 or header[:6] != b"\x7fELF\x02\x01" or int.from_bytes(header[18:20], "little") != 183:
                    raise ValueError("缺少 AArch64 原生网络扩展")
    import ssl
    import hashlib
    ssl.create_default_context()
    hashlib.scrypt(b"dependency-check", salt=b"0123456789abcdef", n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)


def listener_config(interface, address, port, network_data):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,15}", interface) or interface.startswith(("docker", "br", "veth", "virbr", "lo")):
        raise ValueError("必须选择物理局域网接口")
    ip = ipaddress.ip_address(address)
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or not ip.is_private or ip.is_link_local:
        raise ValueError("需要明确的局域网 IPv4 或 ULA IPv6 地址")
    if type(port) is not int or not 1024 <= port <= 65535 or port in (4357, 8123):
        raise ValueError("监听端口无效或与 HA 冲突")
    matches = [item for item in network_data if item.get("ifname") == interface]
    if len(matches) != 1 or matches[0].get("link_type") != "ether":
        raise ValueError("接口身份无效")
    entries = matches[0].get("addr_info", [])
    match = [entry for entry in entries if entry.get("local") == address]
    if len(match) != 1:
        raise ValueError("地址必须属于选定接口")
    network = ipaddress.ip_network(f"{address}/{match[0]['prefixlen']}", strict=False)
    authority = f"[{address}]:{port}" if ip.version == 6 else f"{address}:{port}"
    return {"version": 1, "interface": interface, "address": address, "port": port, "authority": authority, "origin": "https://" + authority, "networks": [str(network)]}


def restore_listener(config):
    interface = config["interface"]
    address = ipaddress.ip_address(config["address"])
    port = config["port"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,15}", interface) or type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("持久监听配置无效")
    directory = Path("/run/systemd/system/haos-manager.socket.d")
    directory.mkdir(mode=0o755, parents=True, exist_ok=True)
    endpoint = f"[{address}]:{port}" if address.version == 6 else f"{address}:{port}"
    content = f"[Socket]\nListenStream=\nListenStream={endpoint}\nBindToDevice={interface}\n"
    destination = directory / "listen.conf"
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as stream:
        stream.write(content)
    subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True)


def initialize():
    dependencies()
    if (ROOT / "private/admin.json").exists():
        raise ValueError("已初始化；拒绝覆盖账号或 TLS 材料")
    web_user = pwd.getpwnam("haos-manager")
    interface = input("物理局域网接口名：").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,15}", interface) or not (Path("/sys/class/net") / interface / "device").exists():
        raise ValueError("该接口没有物理设备身份")
    address = input("该接口的固定局域网监听 IP：").strip()
    port = int(input("HTTPS 端口（1024–65535）：").strip())
    network_data = json.loads(subprocess.check_output(["/sbin/ip", "-json", "address", "show", "dev", interface], timeout=5))
    config = listener_config(interface, address, port, network_data)
    username = input("独立管理员用户名：").strip()
    password = getpass.getpass("独立管理器密码（至少 12 字符）：")
    if password != getpass.getpass("再次输入密码："):
        raise ValueError("密码不一致")
    record = password_record(username, password)
    password = None
    if ROOT.is_symlink():
        raise ValueError("维护目录不能是符号链接")
    ROOT.mkdir(mode=0o750, exist_ok=True)
    if ROOT.stat().st_uid != 0 or ROOT.stat().st_mode & 0o022:
        raise ValueError("维护目录所有者或写权限无效")
    os.chown(ROOT, 0, web_user.pw_gid)
    for name, mode in (("private", 0o700), ("web", 0o750)):
        directory = ROOT / name
        if directory.is_symlink():
            raise ValueError("维护子目录不能是符号链接")
        directory.mkdir(mode=mode, exist_ok=True)
        if directory.stat().st_uid != 0 or directory.stat().st_mode & 0o022:
            raise ValueError("维护子目录权限无效")
        os.chmod(directory, mode)
        os.chown(directory, 0, 0 if name == "private" else web_user.pw_gid)
    webdir = ROOT / "web"
    if (webdir / "tls.key").exists() or (webdir / "tls.crt").exists():
        raise ValueError("已有管理器 TLS 材料；拒绝覆盖")
    subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "365", "-subj", "/CN=Rock5B Host Manager", "-addext", f"subjectAltName=IP:{address}", "-keyout", str(webdir / "tls.key"), "-out", str(webdir / "tls.crt")], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    for name in ("tls.key", "tls.crt"):
        os.chown(webdir / name, 0, web_user.pw_gid)
        os.chmod(webdir / name, 0o640)
    atomic_json(webdir / "config.json", config, mode=0o640)
    os.chown(webdir / "config.json", 0, web_user.pw_gid)
    atomic_json(ROOT / "private/admin.json", record)
    restore_listener(config)
    subprocess.run(["/usr/bin/openssl", "x509", "-in", str(webdir / "tls.crt"), "-noout", "-fingerprint", "-sha256", "-enddate"], check=True)
    print("初始化完成；请带外核对独立 TLS 指纹，然后在本地显式启动 haos-manager.socket。未自动启动或重启 HA。")


def change_password():
    path = ROOT / "private/admin.json"
    record = private_json(path)
    username = record["username"]
    old = getpass.getpass(f"当前密码（{username}）：")
    if not verify_password(record, username, old):
        raise ValueError("当前密码无效")
    new = getpass.getpass("新密码（至少 12 字符）：")
    if new != getpass.getpass("再次输入新密码："):
        raise ValueError("密码不一致")
    if new == old:
        raise ValueError("新密码不得与旧密码相同")
    atomic_json(path, password_record(username, new))
    print("密码已更新。现有网页会话在到期前仍有效，请主动退出登录；未重启任何服务。")


def main():
    parser = argparse.ArgumentParser(prog="haos-rock5b-manager")
    parser.add_argument("command", choices=("init", "restore", "check-deps", "broker", "web", "demo", "passwd"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo-vendor", type=Path, help="仅隔离演示使用的已核验本地终端资源目录")
    args = parser.parse_args()
    if args.command == "demo":
        from .demo import serve
        serve(args.port, args.demo_vendor)
        return
    if args.command == "check-deps":
        dependencies()
        print("私有 aiohttp/SSL/hashlib 导入通过")
        return
    if args.command == "web":
        dependencies()
        from .webapi import serve
        serve(json.loads((ROOT / "web/config.json").read_text()))
        return
    if os.geteuid() != 0:
        raise ValueError("此操作仅允许宿主本地 root")
    if args.command == "init":
        initialize()
    elif args.command == "passwd":
        change_password()
    elif args.command == "restore":
        if (ROOT / "web/config.json").exists():
            restore_listener(json.loads((ROOT / "web/config.json").read_text()))
    elif args.command == "broker":
        from .broker import Broker
        from .operations import Operations
        asyncio.run(Broker(ROOT / "private", pwd.getpwnam("haos-manager").pw_uid, Operations(ROOT / "private")).start("/run/haos-manager/broker.sock"))
