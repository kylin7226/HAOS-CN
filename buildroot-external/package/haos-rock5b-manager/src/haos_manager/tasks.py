import asyncio
from collections import OrderedDict
from pathlib import Path
import secrets
import time

from .auth import atomic_json, private_json


class Tasks:
    def __init__(self, directory, audit, budgets=None):
        self.path = Path(directory) / "tasks.json"
        self.audit = audit
        # Optional longer budget per operation (auto-backup plus the operation itself).
        self.budgets = {str(key): int(value) for key, value in (budgets or {}).items()
                        if isinstance(value, int) and 30 <= value <= 900}
        self.entries = OrderedDict()
        self.runners = set()
        self.lock = asyncio.Lock()
        if self.path.exists():
            saved = private_json(self.path)
            if saved.get("version") != 1 or not isinstance(saved.get("tasks"), list) or len(saved["tasks"]) > 64:
                raise ValueError("任务恢复记录无效")
            for entry in saved["tasks"]:
                entry = {**entry}
                if entry["status"] in ("submitted", "running"):
                    entry["status"] = "unknown"
                    entry["reason"] = "维护进程曾中断；结果须人工确认，不自动重试"
                self.entries[entry["id"]] = entry

    def save(self):
        atomic_json(self.path, {"version": 1, "tasks": [{key: value for key, value in entry.items() if key != "result"} for entry in self.entries.values()]})

    def list(self):
        return [{key: value for key, value in entry.items() if key != "result"} for entry in self.entries.values()]

    def get(self, identity):
        if not isinstance(identity, str) or identity not in self.entries:
            raise ValueError("任务不存在")
        return dict(self.entries[identity])

    def submit(self, operation, function):
        if len(self.runners) >= 8:
            raise ValueError("维护任务数量超限")
        while len(self.entries) >= 64:
            oldest = next((key for key, value in self.entries.items() if value["status"] not in ("submitted", "running")), None)
            if oldest is None:
                raise ValueError("维护任务队列已满")
            del self.entries[oldest]
        identity = secrets.token_urlsafe(18)
        self.entries[identity] = {"id": identity, "operation": operation, "status": "submitted", "time": time.time(), "reason": ""}
        self.save()
        task = asyncio.create_task(self.run(identity, function))
        self.runners.add(task)
        task.add_done_callback(self.runners.discard)
        return self.get(identity)

    async def run(self, identity, function):
        entry = self.entries[identity]
        try:
            async with self.lock:
                entry["status"] = "running"
                self.save()
                try:
                    result = await asyncio.wait_for(function(), getattr(self, "budgets", {}).get(entry["operation"], 300))
                    if result.get("ok") is False or result.get("disabled") is True or result.get("readonly") is True or result.get("status") in ("readonly", "disabled", "failure"):
                        entry.update(status="failure", result=result, reason=result.get("reason", "动作未执行"))
                    elif result.get("status") in ("unknown", "pending"):
                        entry.update(status="unknown", result=result, reason=result.get("reason", "结果须人工确认"))
                    else:
                        entry.update(status="success", result=result)
                except asyncio.CancelledError:
                    entry.update(status="unknown", reason="进程中断；结果须人工确认")
                    raise
                except TimeoutError:
                    entry.update(status="unknown", reason="动作超时；外部系统结果须人工确认，禁止自动重复提交")
                except (ValueError, OSError, KeyError, TypeError):
                    entry.update(status="failure", reason="动作被拒绝或服务不可用；检查宿主日志")
                except Exception:
                    entry.update(status="unknown", reason="动作执行出现未预期异常；结果须人工确认，检查宿主日志")
                finally:
                    try:
                        self.audit(entry["operation"], entry["status"] == "success")
                    except (OSError, ValueError):
                        entry["audit_warning"] = "审计写入失败，动作结果未改变"
                    self.save()
        except asyncio.CancelledError:
            entry.update(status="unknown", reason="进程中断；结果须人工确认")
            self.save()
            raise
