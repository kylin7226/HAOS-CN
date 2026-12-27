import asyncio
from collections import deque
import math
import re
import time

from .protocol import connect, read_message, send_message


def validate_snapshot(data):
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("指标协议版本无效")
    stamp = data.get("sample_time")
    if type(stamp) not in (float, int) or not math.isfinite(stamp) or abs(time.time() - stamp) > 10:
        raise ValueError("指标采样时间无效或过期")
    entries = data.get("metrics")
    if not isinstance(entries, list) or len(entries) > 4096:
        raise ValueError("指标数量超限")
    seen = set()
    for metric in entries:
        if not isinstance(metric, dict):
            raise ValueError("指标必须为对象")
        for key in ("id", "device", "unit", "source", "status", "reason"):
            if not isinstance(metric.get(key), str) or len(metric[key]) > 512:
                raise ValueError("指标字段无效")
        if metric["id"] in seen:
            raise ValueError("指标身份重复")
        seen.add(metric["id"])
        value = metric.get("value")
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
            raise ValueError("指标数值无效")
        if metric["status"] not in ("ok", "unavailable", "warming", "disabled", "error"):
            raise ValueError("指标状态无效")
        if metric["status"] != "ok" and value is not None:
            raise ValueError("无效指标不能提供数值")
    return data


def history_sample(data):
    info = data.get("info")
    thermal_types = info.get("thermal_types") if isinstance(info, dict) else None
    if not isinstance(thermal_types, dict):
        thermal_types = {}

    def priority(metric):
        identity = metric["id"]
        if identity == "cpu.total":
            return 0
        if identity == "memory.used_percent":
            return 1
        if identity.startswith(("gpu.", "npu.")):
            return 2
        kind = thermal_types.get(identity.partition(".")[2], "")
        if isinstance(kind, str) and re.search(r"(?:^|[^a-z0-9])(?:cpu|bigcore[0-9]*|littlecore|gpu|mali|npu)(?:$|[^a-z0-9])", kind, re.IGNORECASE):
            return 3
        return 4

    candidates = [metric for metric in data["metrics"]
                  if metric["id"] in ("cpu.total", "memory.used_percent", "thermal")
                  or metric["id"].startswith(("gpu.", "npu.", "thermal."))]
    trends = sorted(candidates, key=lambda metric: (priority(metric), metric["id"]))[:16]
    return {"sample_time": data["sample_time"],
            "metrics": [{key: metric[key] for key in ("id", "value", "unit", "status")} for metric in trends]}


class Metrics:
    def __init__(self, path="/run/haos-manager-metrics/metrics.sock", uid=0):
        self.path = path
        self.uid = uid
        self.current = None
        self.received = 0
        self.history = deque(maxlen=450)
        self.task = None

    async def start(self):
        self.task = asyncio.create_task(self.collect())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def collect(self):
        while True:
            start = time.monotonic()
            writer = None
            try:
                reader, writer = await connect(self.path, self.uid)
                await send_message(writer, {"operation": "snapshot"})
                data = await read_message(reader)
                if "result" in data:
                    data = data["result"]
                self.current = validate_snapshot(data)
                self.received = time.monotonic()
                self.history.append(history_sample(data))
            except (OSError, ValueError, TimeoutError):
                self.history.append({"sample_time": time.time(), "metrics": []})
            finally:
                if writer:
                    writer.close()
                    await writer.wait_closed()
            await asyncio.sleep(max(0, 2 - (time.monotonic() - start)))

    def snapshot(self):
        if self.current is None or time.monotonic() - self.received > 6:
            stamp = self.current["sample_time"] if self.current is not None else time.time()
            return {"version": 1, "sample_time": stamp, "metrics": [], "status": "unavailable", "reason": "采集服务不可达或样本过期", "info": self.current.get("info", {}) if self.current else {}, "history": list(self.history)}
        return {**self.current, "history": list(self.history)}
