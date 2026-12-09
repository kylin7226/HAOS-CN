"""Runtime-discovered sysfs capabilities; GPU/fan/MPP writes are not board-proven."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import time

from .host import Rejected, fields, integer, readonly, text


class Hardware:
    CPU_ROOT = Path("/sys/devices/system/cpu/cpufreq")
    DEVFREQ_ROOT = Path("/sys/class/devfreq")
    THERMAL_ROOT = Path("/sys/class/thermal")

    def __init__(self, fixture: bool = False):
        self.fixture = fixture
        self.clock = time.monotonic
        self._mpp = None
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
                  "readonly": os.geteuid() != 0, "reason": "volatile sysfs; board behavior not verified"}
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
                {"id": "fan", "kind": "fan", "readonly": True, "reason": "fan tuning not board verified"},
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
            try:
                result.append({"id": path.name, "kind": "cooling", "type": self._read(path / "type"),
                               "state": int(self._read(path / "cur_state")),
                               "max_state": int(self._read(path / "max_state")), "readonly": True,
                               "reason": "fan tuning not board verified"})
            except (OSError, ValueError):
                continue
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

    def preview(self, service: str, changes: dict) -> dict:
        if service == "cpu":
            policy, new = self._validate_cpu(changes)
            return {"ok": True, "service": service, "changes": {"policy": policy["id"], **new},
                    "revision": self.revision(policy), "readonly": False,
                    "reason": "volatile; restores old limits if readback fails; not persistent"}
        if service == "mpp":
            fields(changes, {"enabled", "authorized", "ttl"}, {"enabled", "authorized", "ttl"})
            if type(changes["enabled"]) is not bool or changes["authorized"] is not True:
                raise Rejected("MPP requires separate explicit authorization")
            integer(changes["ttl"], 1, 60)
            return {"ok": True, "service": "mpp", "readonly": not self.fixture,
                    "reason": "fixture reversible temporary enable" if self.fixture else "no board-verified reversible MPP interface"}
        if service in {"gpu", "fan"}:
            fields(changes, {"governor", "frequency", "level"})
            return readonly("GPU/fan tuning not board verified")
        raise Rejected("unsupported hardware configuration")

    def _write_cpu(self, name: str, values: dict):
        path = self.CPU_ROOT / text(name, r"policy[0-9]{1,3}", 10)
        if not path.resolve().is_relative_to(Path("/sys/devices/system/cpu")):
            raise Rejected("unexpected sysfs policy path")
        current = self._cpu(path)
        # Raise max before min when moving the whole interval upward; otherwise min first.
        order = ("max_khz", "min_khz") if values["min_khz"] > current["max_khz"] else ("min_khz", "max_khz")
        files = {"min_khz": "scaling_min_freq", "max_khz": "scaling_max_freq", "governor": "scaling_governor"}
        for key in (*order, "governor"):
            (path / files[key]).write_text(str(values[key]))
        actual = self._cpu(path)
        if any(actual[key] != value for key, value in values.items()):
            raise Rejected("CPU readback mismatch")

    def apply(self, service: str, changes: dict, revision=None) -> dict:
        preview = self.preview(service, changes)
        if preview.get("readonly"):
            return readonly(preview["reason"])
        if service == "mpp":
            self._expire()
            if changes["enabled"] and self._mpp:
                raise Rejected("MPP temporary authorization already active")
            self._mpp = ({"deadline": self.clock() + changes["ttl"]} if changes["enabled"] else None)
            return {"ok": True, "fixture": True, "enabled": self._mpp is not None,
                    "restores_old_value": True}
        policy, new = self._validate_cpu(changes)
        if revision != self.revision(policy):
            raise Rejected("stale CPU policy revision")
        old = {key: policy[key] for key in new}
        if self.fixture:
            next(p for p in self._cpus if p["id"] == policy["id"]).update(new)
        else:
            if os.geteuid() != 0:
                return readonly("CPU writes require the root broker")
            try:
                self._write_cpu(policy["id"], new)
            except (OSError, Rejected):
                try:
                    self._write_cpu(policy["id"], old)
                except (OSError, Rejected):
                    return {"ok": False, "reason": "CPU write failed; old limits could not be verified", "restored": False}
                return {"ok": False, "reason": "CPU write/readback failed; old limits restored", "restored": True}
        return {"ok": True, "fixture": self.fixture, "policy": policy["id"], "values": new,
                "persistent": False}
