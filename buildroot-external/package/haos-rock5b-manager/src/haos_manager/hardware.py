"""Runtime-discovered sysfs capabilities; CPU/GPU/MPP writes stay disabled."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re
import time

from .host import Rejected, fields, integer, readonly, text


class Hardware:
    CPU_ROOT = Path("/sys/devices/system/cpu/cpufreq")
    DEVFREQ_ROOT = Path("/sys/class/devfreq")
    THERMAL_ROOT = Path("/sys/class/thermal")
    FAN_TYPE = re.compile(r"^(?:pwm-fan|fan)$", re.I)
    FAN_REASON = ("两线风扇无 RPM 传感器，PWM 不证明转动；写入 sysfs cur_state 档位 0–max_state 立即生效且重启不保留。"
                  "温度低于 55 °C 时温控不会改写手动档位，超过 55 °C 后温控可能覆盖手动值；设为 0 恢复自动调速。")

    def __init__(self, fixture: bool = False):
        self.fixture = fixture
        self.clock = time.monotonic
        self._mpp = None
        self._fan_fixture = 0
        self._cpus = [{"id": "policy0", "kind": "cpu", "governor": "performance",
                       "available_governors": ["performance", "schedutil"],
                       "min_khz": 408000, "max_khz": 1800000,
                       "hardware_min_khz": 408000, "hardware_max_khz": 1800000,
                       "available_frequencies": [408000, 600000, 1200000, 1800000],
                       "current_khz": 1800000, "readonly": False, "reason": "fixture only"}]

    @staticmethod
    def _read(path: Path) -> str:
        with path.open() as handle:
            return handle.read(4096).strip()

    def _cpu(self, path: Path) -> dict:
        result = {"id": path.name, "kind": "cpu", "governor": self._read(path / "scaling_governor"),
                  "available_governors": self._read(path / "scaling_available_governors").split(),
                  "min_khz": int(self._read(path / "scaling_min_freq")),
                  "max_khz": int(self._read(path / "scaling_max_freq")),
                  "hardware_min_khz": int(self._read(path / "cpuinfo_min_freq")),
                  "hardware_max_khz": int(self._read(path / "cpuinfo_max_freq")),
                  "readonly": True, "reason": "CPU runtime writes disabled in production until persistent recovery and board verification"}
        try:
            result["available_frequencies"] = [int(v) for v in self._read(path / "scaling_available_frequencies").split()]
        except FileNotFoundError:
            result["available_frequencies"] = []
        try:
            result["current_khz"] = int(self._read(path / "scaling_cur_freq"))
        except OSError:
            result["current_khz"] = None
        return result

    def _expire(self):
        if self._mpp and self.clock() >= self._mpp["deadline"]:
            self._mpp = None  # The old fixture value is restored, not a host knob.

    def snapshot(self) -> list[dict]:
        self._expire()
        if self.fixture:
            return copy.deepcopy(self._cpus) + [
                {"id": "gpu", "kind": "gpu", "readonly": True, "reason": "GPU tuning not board verified"},
                {"id": "fan", "kind": "fan", "type": "pwm-fan", "state": self._fan_fixture,
                 "min_state": 0, "max_state": 6, "readonly": False, "persistent": False,
                 "reason": "fixture only; " + self.FAN_REASON},
                {"id": "mpp", "kind": "mpp", "enabled": self._mpp is not None,
                 "readonly": False, "reason": "temporary explicit authorization; fixture only"}]
        result = []
        for path in sorted(self.CPU_ROOT.glob("policy*")):
            if not re.fullmatch(r"policy[0-9]+", path.name):
                continue
            try:
                if not path.resolve().is_relative_to(Path("/sys/devices")):
                    raise Rejected("unexpected sysfs policy")
                result.append(self._cpu(path))
            except (OSError, ValueError):
                result.append({"id": path.name, "kind": "cpu", "readonly": True,
                               "reason": "incomplete cpufreq policy"})
        for path in sorted(self.DEVFREQ_ROOT.glob("*")):
            item = {"id": path.name, "kind": "devfreq", "readonly": True,
                    "reason": "GPU/NPU tuning not board verified"}
            for key, filename in (("governor", "governor"), ("current_hz", "cur_freq"),
                                  ("available_governors", "available_governors"),
                                  ("available_frequencies", "available_frequencies")):
                try:
                    value = self._read(path / filename)
                    item[key] = value.split() if key.startswith("available") else value
                except OSError:
                    item[key] = None
            result.append(item)
        for path in sorted(self.THERMAL_ROOT.glob("cooling_device*")):
            if not re.fullmatch(r"cooling_device[0-9]+", path.name):
                continue
            try:
                kind = self._read(path / "type")
                state = int(self._read(path / "cur_state"))
                max_state = int(self._read(path / "max_state"))
                try:
                    min_state = max(0, int(self._read(path / "min_state")))
                except FileNotFoundError:
                    min_state = 0
            except (OSError, ValueError):
                continue
            fan = bool(self.FAN_TYPE.fullmatch(kind)) and max_state > min_state and max_state <= 16
            result.append({"id": path.name, "kind": "fan" if fan else "cooling", "type": kind,
                           "state": state, "min_state": min_state, "max_state": max_state,
                           "readonly": not fan, "persistent": False,
                           "reason": self.FAN_REASON if fan else "非风扇 cooling device；只读"})
        result.append({"id": "mpp", "kind": "mpp", "readonly": True,
                       "reason": "no verified reversible MPP enable interface; explicit authorization alone is insufficient"})
        return result

    @staticmethod
    def revision(policy: dict) -> str:
        value = {key: policy.get(key) for key in ("id", "governor", "min_khz", "max_khz",
                 "available_governors", "available_frequencies", "hardware_min_khz", "hardware_max_khz")}
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def _validate_cpu(self, changes: dict):
        fields(changes, {"policy", "governor", "min_khz", "max_khz"}, {"policy"})
        name = text(changes["policy"], r"policy[0-9]{1,3}", 10)
        if len(changes) == 1:
            raise Rejected("empty CPU changes")
        policy = next((p for p in self.snapshot() if p["id"] == name and p["kind"] == "cpu"), None)
        if policy is None or policy.get("readonly"):
            raise Rejected("CPU policy unavailable or readonly")
        low = integer(changes.get("min_khz", policy["min_khz"]), policy["hardware_min_khz"], policy["hardware_max_khz"])
        high = integer(changes.get("max_khz", policy["max_khz"]), low, policy["hardware_max_khz"])
        if policy["available_frequencies"] and any(v not in policy["available_frequencies"] for v in (low, high)):
            raise Rejected("frequency not available for policy")
        governor = changes.get("governor", policy["governor"])
        if governor not in policy["available_governors"]:
            raise Rejected("governor not available for policy")
        return policy, {"governor": governor, "min_khz": low, "max_khz": high}

    def _fan_device(self):
        return next((entry for entry in self.snapshot()
                     if entry.get("kind") == "fan" and entry.get("readonly") is False), None)

    @staticmethod
    def _fan_revision(item: dict) -> str:
        value = {key: item.get(key) for key in ("id", "type", "min_state", "max_state", "state")}
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def preview(self, service: str, changes: dict) -> dict:
        if service == "cpu":
            if not self.fixture:
                fields(changes, {"policy", "governor", "min_khz", "max_khz"}, {"policy"})
                return readonly("CPU runtime writes are disabled in production until persistent recovery and board verification")
            policy, new = self._validate_cpu(changes)
            return {"ok": True, "service": service, "changes": {"policy": policy["id"], **new},
                    "revision": self.revision(policy), "readonly": False,
                    "reason": "fixture only; volatile; restores old limits if readback fails; not persistent"}
        if service == "mpp":
            fields(changes, {"enabled", "authorized", "ttl"}, {"enabled", "authorized", "ttl"})
            if type(changes["enabled"]) is not bool or changes["authorized"] is not True:
                raise Rejected("MPP requires separate explicit authorization")
            integer(changes["ttl"], 1, 60)
            return {"ok": True, "service": "mpp", "readonly": not self.fixture,
                    "reason": "fixture reversible temporary enable" if self.fixture else "no board-verified reversible MPP interface"}
        if service == "fan":
            fields(changes, {"level"})
            item = self._fan_device()
            if item is None:
                return readonly("pwm-fan cooling device unavailable")
            level = integer(changes["level"], item["min_state"], item["max_state"])
            return {"ok": True, "service": "fan", "readonly": False, "supported": True,
                    "changes": {"level": level, "device": item["id"]},
                    "current": item["state"], "min_state": item["min_state"],
                    "max_state": item["max_state"], "revision": self._fan_revision(item),
                    "persistent": False, "effect": "写入 sysfs cooling_device cur_state 并回读；重启不保留",
                    "reason": self.FAN_REASON}
        if service == "gpu":
            fields(changes, {"governor", "frequency", "level"})
            return readonly("GPU tuning not board verified")
        raise Rejected("unsupported hardware configuration")

    def apply(self, service: str, changes: dict, revision=None) -> dict:
        preview = self.preview(service, changes)
        if preview.get("readonly"):
            return readonly(preview["reason"])
        if service == "fan":
            item = self._fan_device()
            if revision != self._fan_revision(item):
                raise Rejected("stale fan state revision")
            level = integer(changes["level"], item["min_state"], item["max_state"])
            if self.fixture:
                self._fan_fixture = level
                return {"ok": True, "fixture": True, "device": "fan", "state": level,
                        "previous_state": item["state"], "persistent": False, "reason": self.FAN_REASON}
            path = self.THERMAL_ROOT / item["id"] / "cur_state"
            with path.open("w") as handle:
                handle.write(f"{level}\n")
            readback = int(self._read(path))
            if readback != level:
                raise Rejected("fan state readback mismatch")
            return {"ok": True, "fixture": False, "device": item["id"], "state": readback,
                    "previous_state": item["state"], "max_state": item["max_state"],
                    "persistent": False, "reason": self.FAN_REASON}
        if service == "mpp":
            self._expire()
            if changes["enabled"] and self._mpp:
                raise Rejected("MPP temporary authorization already active")
            self._mpp = ({"deadline": self.clock() + changes["ttl"]} if changes["enabled"] else None)
            return {"ok": True, "fixture": True, "enabled": self._mpp is not None,
                    "restores_old_value": True}
        if not self.fixture:
            return readonly("CPU runtime writes are disabled in production until persistent recovery and board verification")
        policy, new = self._validate_cpu(changes)
        if revision != self.revision(policy):
            raise Rejected("stale CPU policy revision")
        next(p for p in self._cpus if p["id"] == policy["id"]).update(new)
        return {"ok": True, "fixture": True, "policy": policy["id"], "values": new,
                "persistent": False}
