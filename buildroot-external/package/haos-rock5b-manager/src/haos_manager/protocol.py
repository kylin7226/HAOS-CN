import asyncio
import json
import os
import socket
import stat
import struct

MAX_MESSAGE = 1024 * 1024


def peer_uid(sock):
    return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


async def read_message(reader, timeout=10):
    raw = await asyncio.wait_for(reader.readline(), timeout)
    if not raw or len(raw) > MAX_MESSAGE or not raw.endswith(b"\n"):
        raise ValueError("私有协议消息无效")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("私有协议必须为对象")
    return data


async def send_message(writer, data):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode() + b"\n"
    if len(raw) > MAX_MESSAGE:
        raise ValueError("私有协议输出超限")
    writer.write(raw)
    await asyncio.wait_for(writer.drain(), 10)


async def close_writer(writer, timeout=2):
    if writer is None:
        return
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), timeout)
    except TimeoutError:
        abort = getattr(getattr(writer, "transport", None), "abort", None)
        if abort is not None:
            abort()
    except OSError:
        pass


async def connect(path, uid=0):
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != uid or info.st_mode & 0o007:
        raise ValueError("私有 socket 身份或权限无效")
    reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(path, limit=MAX_MESSAGE + 1), 5)
    if peer_uid(writer.get_extra_info("socket")) != uid:
        await close_writer(writer)
        raise ValueError("私有服务身份无效")
    return reader, writer


async def rpc(path, operation, params=None, uid=0):
    reader, writer = await connect(path, uid)
    try:
        await send_message(writer, {"operation": operation, "params": params or {}})
        result = await read_message(reader, timeout=40)
        if "error" in result:
            raise ValueError(result["error"])
        return result["result"]
    finally:
        await close_writer(writer)
