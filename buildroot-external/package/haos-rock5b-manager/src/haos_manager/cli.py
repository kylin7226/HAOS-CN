import argparse
import asyncio
import getpass
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys

from .auth import atomic_json, password_record, private_json, verify_password

ROOT = Path("/mnt/data/haos-manager")
DEFAULT_PORT = 58765
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "HaosP@ssw0rd"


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


def listener_config(port=DEFAULT_PORT):
    if type(port) is not int or not 1024 <= port <= 65535 or port in (4357, 8123):
        raise ValueError("监听端口无效或与 HA 冲突")
    return {"version": 2, "listen": "all", "port": port}


def normalize_listener_config(config):
    if not isinstance(config, dict):
        raise ValueError("监听配置无效")
    version = config.get("version")
    if version == 1:
        return listener_config(config.get("port"))
    if version == 2 and config.get("listen") == "all":
        return listener_config(config.get("port"))
    raise ValueError("监听配置版本或模式无效")


def restore_listener(config):
    port = normalize_listener_config(config)["port"]
    directory = Path("/run/systemd/system/haos-manager.socket.d")
    directory.mkdir(mode=0o755, parents=True, exist_ok=True)
    content = f"[Socket]\nListenStream=\nListenStream={port}\nBindIPv6Only=both\n"
    destination = directory / "listen.conf"
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as stream:
        stream.write(content)
    subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True)


def _prepare_directories(web_user):
    if ROOT.is_symlink():
        raise ValueError("维护目录不能是符号链接")
    ROOT.mkdir(mode=0o750, exist_ok=True)
    if ROOT.stat().st_uid != 0 or ROOT.stat().st_mode & 0o022:
        raise ValueError("维护目录所有者或写权限无效")
    os.chmod(ROOT, 0o750)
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


def ensure_initialized():
    dependencies()
    web_user = pwd.getpwnam("haos-manager")
    admin_path = ROOT / "private" / "admin.json"
    config_path = ROOT / "web" / "config.json"
    for path in (admin_path, config_path):
        if path.is_symlink():
            raise ValueError("管理器配置不能是符号链接")
    admin_exists = admin_path.exists()
    config_exists = config_path.exists()
    if admin_exists != config_exists:
        raise ValueError("管理器初始化状态不完整；拒绝覆盖或补写")
    if not admin_exists:
        _prepare_directories(web_user)
        config = listener_config(DEFAULT_PORT)
        record = password_record(DEFAULT_USERNAME, DEFAULT_PASSWORD)
        atomic_json(config_path, config, mode=0o640)
        os.chown(config_path, 0, web_user.pw_gid)
        atomic_json(admin_path, record)
        restore_listener(config)
        print("管理器已自动初始化：用户名 admin，默认端口 58765，监听所有网卡，HTTP。")
        return config
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise ValueError("监听配置无效") from exc
    config = normalize_listener_config(raw)
    if raw != config:
        atomic_json(config_path, config, mode=0o640)
        os.chown(config_path, 0, web_user.pw_gid)
    restore_listener(config)
    return config


def initialize():
    return ensure_initialized()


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


def ssh_confirm(transaction_id, code):
    dependencies()
    connection = os.environ.get("SSH_CONNECTION")
    if not connection:
        raise ValueError("必须从真实新 SSH 连接执行确认；网页终端或串口不满足")
    if not isinstance(code, str) or len(code) != 32 or any(ch not in "0123456789abcdef" for ch in code):
        raise ValueError("确认码无效")
    from .host import Store
    from .ssh_live import LiveSSH
    live = LiveSSH(Store(ROOT / "private"))
    if transaction_id is None:
        transaction = live._transaction()
        if not transaction or transaction["phase"] not in {"trial", "final"}:
            raise ValueError("没有等待新 SSH 连接确认的事务")
        transaction_id = transaction["id"]
    result = live.confirm_from_ssh(transaction_id, code, connection)
    print(json.dumps(result, ensure_ascii=False))
    if result.get("ok") is not True:
        sys.exit(1)


def reconcile_ssh():
    from .host import Rejected, Store
    from .ssh_live import LiveSSH
    try:
        result = LiveSSH(Store(ROOT / "private")).reconcile_boot()
    except (Rejected, OSError, ValueError) as exc:
        print(f"SSH开机对账未执行：{exc}", file=sys.stderr)
        return
    print(f"SSH开机对账：{result.get('status')}；{result.get('reason', '')}")


def main():
    parser = argparse.ArgumentParser(prog="haos-manager")
    parser.add_argument("command", choices=("init", "restore", "check-deps", "broker", "web", "demo", "passwd", "ssh-confirm"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo-vendor", type=Path, help="仅隔离演示使用的已核验本地终端资源目录")
    parser.add_argument("--code", help="ssh-confirm 使用的一次性确认码")
    parser.add_argument("--transaction", help="ssh-confirm 使用的可选事务 ID")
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
        config = normalize_listener_config(json.loads((ROOT / "web/config.json").read_text()))
        serve(config)
        return
    if os.geteuid() != 0:
        raise ValueError("此操作仅允许宿主本地 root")
    if args.command == "init":
        initialize()
    elif args.command == "passwd":
        change_password()
    elif args.command == "ssh-confirm":
        from .host import Rejected
        try:
            ssh_confirm(args.transaction, args.code)
        except (ValueError, Rejected, OSError) as exc:
            print(json.dumps({"ok": False, "status": "rejected", "reason": str(exc),
                              "hint": "确认失败常见原因：使用了旧连接（请重新建立 SSH 连接）、确认码已轮换、事务已超时回滚。"},
                             ensure_ascii=False))
            sys.exit(1)
    elif args.command == "restore":
        ensure_initialized()
        reconcile_ssh()
    elif args.command == "broker":
        from .broker import Broker
        from .operations import Operations
        asyncio.run(Broker(ROOT / "private", pwd.getpwnam("haos-manager").pw_uid, Operations(ROOT / "private")).start("/run/haos-manager/broker.sock"))
