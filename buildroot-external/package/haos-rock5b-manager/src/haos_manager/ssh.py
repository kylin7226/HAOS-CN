from __future__ import annotations

import base64
import copy
from dataclasses import dataclass
import hashlib
import hmac
import math
import secrets
import threading
import time

from .host import Rejected, Store, fields, integer, readonly, text
from .ssh_keys import parse_public_key


def _fixture_key(raw, comment):
    algorithm = b"ssh-ed25519"
    blob = len(algorithm).to_bytes(4, "big") + algorithm + (32).to_bytes(4, "big") + bytes.fromhex(raw)
    return "ssh-ed25519 " + base64.b64encode(blob).decode() + " " + comment


FIXTURE_KEY = _fixture_key("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "fixture-rescue")
FIXTURE_SECOND_KEY = _fixture_key("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "fixture-new")
LIVE_PHASES = {"armed", "trial", "final", "disable"}


@dataclass(frozen=True)
class ConnectionProof:
    transport: str
    boot_id: str
    generation: str
    session_id: str
    started_mono: float
    port: int | None
    fingerprint: str | None
    authenticated: bool


class SSH:
    REASON = "SSH 修改暂未支持：真实 Dropbear 写入、独立宿主回退守护和新连接证明尚未接入；当前仅提供只读查看"
    TTL = 300

    def __init__(self, store: Store, fixture: bool = False, clock=time.monotonic):
        if type(fixture) is not bool or fixture != store.fixture:
            raise Rejected("SSH fixture must match the private store")
        self.store = store
        self.fixture = fixture
        self.clock = clock
        self.boot_id = "fixture-boot"
        self.lock = threading.RLock()
        self.previews = {}
        self.sources = [{"id": name, "present": False, "readable": True} for name in ("boot-config", "usb-config")] if fixture else []
        self.occupied_ports = {4357, 8123, 8443, 8099}
        self.fail_next = set()

    def _initial(self):
        key = {**parse_public_key(FIXTURE_KEY), "source": "fixture", "verified": True, "readonly": False}
        config = {"enabled": True, "port": 22222, "keys": [key]}
        return {"version": 1, "revision": 0, "committed": config, "effective": copy.deepcopy(config), "ports": [22222]}

    def _configuration(self, config):
        if type(config) is not dict or type(config.get("enabled")) is not bool:
            raise Rejected("invalid SSH persistent configuration")
        integer(config.get("port"), 1024, 65535)
        keys = config.get("keys")
        if type(keys) is not list or not 1 <= len(keys) <= 8:
            raise Rejected("invalid SSH key state")
        fingerprints = set()
        for key in keys:
            if type(key) is not dict or type(key.get("verified")) is not bool or type(key.get("readonly")) is not bool:
                raise Rejected("invalid SSH key metadata")
            parsed = parse_public_key(key.get("line"))
            if any(parsed[name] != key.get(name) for name in parsed) or parsed["fingerprint"] in fingerprints:
                raise Rejected("invalid SSH key identity")
            text(key.get("source"), r"fixture|manager", 16)
            fingerprints.add(parsed["fingerprint"])
        return config

    def _validate_state(self, value):
        if type(value) is not dict or type(value.get("version")) is not int or value["version"] != 1:
            raise Rejected("invalid SSH state version")
        integer(value.get("revision"), 0, 2**53 - 1)
        for name in ("committed", "effective"):
            self._configuration(value.get(name))
        ports = value.get("ports")
        if type(ports) is not list or len(ports) > 2:
            raise Rejected("invalid SSH port state")
        for port in ports:
            integer(port, 1024, 65535)
        if len(set(ports)) != len(ports):
            raise Rejected("invalid SSH port state")
        return value

    def _state(self):
        value = self.store.read("ssh-state.json", "missing")
        if value == "missing":
            if self.store.read("ssh-transaction.json", "missing") != "missing":
                raise Rejected("SSH state missing with recovery record")
            value = self._initial()
            self.store.write("ssh-state.json", value)
        return self._validate_state(value)

    def _transaction(self):
        value = self.store.read("ssh-transaction.json", "missing")
        if value == "missing":
            return None
        if type(value) is not dict or type(value.get("version")) is not int or value["version"] != 1:
            raise Rejected("invalid SSH transaction version")
        text(value.get("id"), r"[a-f0-9]{32}", 32)
        phase = value.get("phase")
        if phase not in LIVE_PHASES | {"committed", "rolled_back", "recovery_required"}:
            raise Rejected("invalid SSH transaction phase")
        if type(value.get("deadline")) not in (int, float) or not math.isfinite(value["deadline"]):
            raise Rejected("invalid SSH transaction deadline")
        old = self._validate_state(value.get("old"))["committed"]
        candidate = self._configuration(value.get("candidate"))
        kind = value.get("kind")
        if kind not in {"disable", "configure"} or candidate["enabled"] != (kind == "configure"):
            raise Rejected("invalid SSH transaction intent")
        if kind == "disable" and (not old["enabled"] or any(candidate[name] != old[name] for name in ("port", "keys"))):
            raise Rejected("invalid SSH disable transaction")
        if phase in {"trial", "final", "disable"} and (phase == "disable") != (kind == "disable"):
            raise Rejected("invalid SSH confirmation transport")
        expected = value.get("expected")
        fingerprints = {key["fingerprint"] for key in candidate["keys"]}
        if type(expected) is not list or not 1 <= len(expected) <= 8:
            raise Rejected("invalid SSH expected keys")
        for fingerprint in expected:
            text(fingerprint, r"SHA256:[A-Za-z0-9+/]{43}", 50)
            if fingerprint not in fingerprints:
                raise Rejected("invalid SSH expected key identity")
        if len(set(expected)) != len(expected):
            raise Rejected("duplicate SSH expected key identity")
        text(value.get("boot_id"), r"[A-Za-z0-9-]{1,64}", 64)
        text(value.get("source_revision"), r"[a-f0-9]{64}", 64)
        if value.get("first_session") is not None:
            text(value["first_session"], r"[a-f0-9]{32}", 32)
        if phase in {"trial", "final", "disable"}:
            text(value.get("code_hash"), r"[a-f0-9]{64}", 64)
            text(value.get("generation"), r"[a-f0-9]{32}", 32)
            if type(value.get("phase_started")) not in (int, float) or not math.isfinite(value["phase_started"]):
                raise Rejected("invalid SSH phase time")
            if phase == "final" and value.get("first_session") is None:
                raise Rejected("missing SSH first connection identity")
        if phase == "rolled_back":
            if value.get("restored") is not True:
                raise Rejected("invalid SSH restoration evidence")
            state = self._state()
            if state["committed"] != old or state["effective"] != old or state["ports"] != ([old["port"]] if old["enabled"] else []):
                raise Rejected("SSH restoration does not match current state")
        if phase == "recovery_required" and value.get("restored") is not False:
            raise Rejected("invalid SSH recovery evidence")
        return value

    def _fail(self, stage):
        if stage in self.fail_next:
            self.fail_next.remove(stage)
            raise Rejected("injected SSH fixture failure")

    def _sources(self):
        if type(self.sources) is not list or len(self.sources) > 2:
            raise Rejected("invalid CONFIG source state")
        result = []
        for item in self.sources:
            fields(item, {"id", "present", "readable", "authorized_keys"}, {"id", "present", "readable"})
            if item["id"] not in ("boot-config", "usb-config") or any(type(item[k]) is not bool for k in ("present", "readable")):
                raise Rejected("invalid CONFIG source identity")
            raw = item.get("authorized_keys")
            if raw is not None and (not isinstance(raw, str) or len(raw.encode()) > 65536):
                raise Rejected("CONFIG public key input exceeds limit")
            result.append({"id": item["id"], "present": item["present"], "readable": item["readable"],
                           "digest": hashlib.sha256((raw or "").encode()).hexdigest(),
                           "has_keys": raw is not None})
        return sorted(result, key=lambda item: item["id"])

    def _source_revision(self):
        return hashlib.sha256(repr(self._sources()).encode()).hexdigest()

    def _check_sources(self):
        for source in self._sources():
            if not source["readable"] or source["present"]:
                raise Rejected("CONFIG来源存在或不可确认；官方导入可能覆盖公钥，缺少authorized_keys时也会删除公钥并停止SSH")

    def _check_port(self, candidate, old):
        if candidate["port"] != old["port"] and candidate["port"] in self.occupied_ports:
            raise Rejected("SSH端口与已有监听或保留服务冲突")

    def _candidate(self, changes, old):
        fields(changes, {"enabled", "port", "add_keys", "remove_keys"})
        if not changes:
            raise Rejected("empty SSH changes")
        if "enabled" in changes and type(changes["enabled"]) is not bool:
            raise Rejected("SSH enabled must be boolean")
        if changes.get("enabled") is False and set(changes) != {"enabled"}:
            raise Rejected("停用SSH必须单独操作，不与端口或公钥变更合并")
        candidate = copy.deepcopy(old)
        if "enabled" in changes:
            candidate["enabled"] = changes["enabled"]
        if "port" in changes:
            candidate["port"] = integer(changes["port"], 1024, 65535)
        for name in ("add_keys", "remove_keys"):
            if name in changes and (type(changes[name]) is not list or not 1 <= len(changes[name]) <= 8):
                raise Rejected("invalid SSH key change list")
        additions = []
        existing = {key["fingerprint"]: key for key in old["keys"]}
        for line in changes.get("add_keys", []):
            key = {**parse_public_key(line), "source": "manager", "verified": False, "readonly": False}
            if key["fingerprint"] in existing or key["fingerprint"] in additions:
                raise Rejected("duplicate SSH key fingerprint")
            additions.append(key["fingerprint"])
            candidate["keys"].append(key)
        removals = changes.get("remove_keys", [])
        if len(set(removals)) != len(removals):
            raise Rejected("duplicate SSH key removal")
        for fingerprint in removals:
            text(fingerprint, r"SHA256:[A-Za-z0-9+/]{43}", 50)
            if fingerprint not in existing or existing[fingerprint]["readonly"]:
                raise Rejected("公钥不存在或属于不可接管的外部条目")
        candidate["keys"] = [key for key in candidate["keys"] if key["fingerprint"] not in removals]
        if not 1 <= len(candidate["keys"]) <= 8 or len(old["keys"]) + len(additions) > 8:
            raise Rejected("必须保留有效公钥，试运行公钥总数不得超过8把")
        if not any(key["verified"] for key in candidate["keys"]) and not additions:
            raise Rejected("不能删除最后一把已验证救援公钥；先新增并验证替代公钥")
        if not candidate["enabled"] and (additions or removals):
            raise Rejected("公钥变更须先启用SSH并通过新连接验证")
        self._check_port(candidate, old)
        if candidate == old:
            raise Rejected("SSH configuration is unchanged")
        expected = additions or [key["fingerprint"] for key in candidate["keys"] if key["verified"]]
        return candidate, expected

    def _view(self, transaction):
        if transaction is None:
            return None
        view = {"id": transaction["id"], "phase": transaction["phase"],
                "remaining_seconds": max(0, math.ceil(transaction["deadline"] - self.clock())) if transaction["phase"] in LIVE_PHASES else 0,
                "old_port": transaction["old"]["committed"]["port"], "new_port": transaction["candidate"]["port"],
                "restored": transaction.get("restored"), "reason": transaction.get("reason", "fixture only; no host SSH changes")}
        if transaction["phase"] in LIVE_PHASES:
            if transaction["phase"] == "disable":
                view["step"], view["steps"] = 1, 1
            else:
                view["step"] = 2 if transaction["phase"] == "final" else 1
                view["steps"] = transaction.get("steps", 2) if transaction.get("steps") in (1, 2) else 2
        return view

    def snapshot(self):
        with self.lock:
            if not self.fixture:
                return {**readonly(self.REASON), "supported": False, "fixture": False, "status": "unavailable",
                        "enabled": None, "port": None, "configured": {}, "public_keys": [], "sources": [], "pending": None,
                        "last_transaction": None}
            self.expire()
            state = self._state()
            transaction = self._transaction()
            live = transaction is not None and transaction["phase"] in LIVE_PHASES | {"recovery_required"}
            effective = state["effective"]
            verified = [key for key in effective["keys"] if key["verified"]]
            sources = [{"id": item["id"], "present": item["present"], "readable": item["readable"],
                        "reason": "CONFIG会覆盖或删除公钥并启停SSH" if item["present"] else "fixture source not present"} for item in self._sources()]
            conflict = any(source["present"] or not source["readable"] for source in sources)
            return {"ok": True, "fixture": True, "supported": not conflict, "readonly": conflict,
                    "reason": "CONFIG来源冲突，拒绝写入" if conflict else "隔离内存事务；不修改真实SSH",
                    "status": "active" if effective["enabled"] else "inactive", "enabled": effective["enabled"],
                    "port": effective["port"], "listening_ports": state["ports"], "revision": state["revision"],
                    "configured": {key: state["committed"][key] for key in ("enabled", "port")},
                    "public_keys": [{key: value for key, value in item.items() if key != "line"} |
                                    {"protected": item["verified"] and len(verified) == 1} for item in effective["keys"]],
                    "sources": sources, "pending": self._view(transaction) if live else None,
                    "last_transaction": self._view(transaction) if transaction and not live else None}

    def preview(self, changes):
        with self.lock:
            if not self.fixture:
                return {**readonly(self.REASON), "supported": False, "fixture": False}
            self.expire()
            transaction = self._transaction()
            if transaction and transaction["phase"] in LIVE_PHASES | {"recovery_required"}:
                raise Rejected("已有SSH事务，先确认或恢复，不得重复提交")
            self._check_sources()
            state = self._state()
            candidate, expected = self._candidate(changes, state["committed"])
            diff = {key: {"old": state["committed"][key], "new": candidate[key]} for key in ("enabled", "port") if candidate[key] != state["committed"][key]}
            old_keys = {key["fingerprint"] for key in state["committed"]["keys"]}
            new_keys = {key["fingerprint"] for key in candidate["keys"]}
            diff.update(add_keys=sorted(new_keys - old_keys), remove_keys=sorted(old_keys - new_keys))
            now = self.clock()
            self.previews = {key: val for key, val in self.previews.items() if val["expires"] > now}
            if len(self.previews) >= 8:
                raise Rejected("SSH preview limit exceeded")
            token = secrets.token_urlsafe(32)
            self.previews[token] = {"expires": now + 120, "revision": state["revision"], "source_revision": self._source_revision(),
                                    "candidate": candidate, "expected": expected}
            return {"ok": True, "fixture": True, "supported": True, "readonly": False, "preview_token": token,
                    "revision": state["revision"], "diff": diff, "expires_in": 120,
                    "reason": "隔离预览；应用后仍须新连接确认，不代表真实SSH生效"}

    def _challenge(self, transaction):
        code = secrets.token_hex(16)
        transaction["code_hash"] = hashlib.sha256(code.encode()).hexdigest()
        transaction["generation"] = secrets.token_hex(16)
        transaction["phase_started"] = self.clock()
        self.store.write("ssh-transaction.json", transaction)
        return code

    def _pending_result(self, transaction, code):
        if transaction["phase"] == "disable":
            step, steps = 1, 1
        else:
            steps = transaction.get("steps", 2) if transaction.get("steps") in (1, 2) else 2
            step = 2 if transaction["phase"] == "final" else 1
        return {"ok": True, "status": "awaiting_confirmation", "fixture": True,
                "transaction": self._view(transaction), "confirmation_code": code,
                "step": step, "steps": steps,
                "reason": "隔离试运行，尚未提交；确认与回退均不操作真实SSH"}

    def _install(self, state, candidate, ports, stage):
        self._fail(stage)
        state["effective"] = copy.deepcopy(candidate)
        state["ports"] = ports
        self.store.write("ssh-state.json", state)
        self._fail("readback")
        if self._state()["effective"] != candidate or self._state()["ports"] != ports:
            raise Rejected("SSH fixture readback failed")

    def apply(self, preview_token, confirm):
        with self.lock:
            if not self.fixture:
                return readonly(self.REASON)
            self.expire()
            if confirm is not True:
                raise Rejected("必须明确确认SSH失联风险")
            text(preview_token, r"[A-Za-z0-9_-]{43}", 43)
            preview = self.previews.pop(preview_token, None)
            state = self._state()
            transaction = self._transaction()
            if transaction and transaction["phase"] in LIVE_PHASES | {"recovery_required"}:
                raise Rejected("已有SSH事务")
            if not preview or preview["expires"] <= self.clock() or preview["revision"] != state["revision"] or preview["source_revision"] != self._source_revision():
                raise Rejected("SSH预览过期或状态/CONFIG来源变化")
            self._check_sources()
            candidate = preview["candidate"]
            self._check_port(candidate, state["committed"])
            if state["revision"] >= 2**53 - 3:
                raise Rejected("SSH revision exhausted")
            transaction = {"version": 1, "id": secrets.token_hex(16), "phase": "armed",
                           "kind": "configure" if candidate["enabled"] else "disable", "old": copy.deepcopy(state),
                           "candidate": candidate, "expected": preview["expected"], "deadline": self.clock() + self.TTL,
                           "boot_id": self.boot_id, "source_revision": self._source_revision(), "first_session": None}
            self.store.write("ssh-transaction.json", transaction)
            try:
                state["revision"] += 1
                if not candidate["enabled"]:
                    trial = candidate
                    ports = []
                    transaction["phase"] = "disable"
                else:
                    trial = copy.deepcopy(candidate)
                    trial["keys"] = copy.deepcopy(state["committed"]["keys"]) + [key for key in trial["keys"] if key["fingerprint"] not in {key["fingerprint"] for key in state["committed"]["keys"]}]
                    ports = sorted({candidate["port"], *([state["committed"]["port"]] if state["committed"]["enabled"] else [])})
                    transaction["phase"] = "trial"
                final_ports = [candidate["port"]] if candidate["enabled"] else []
                transaction["steps"] = 1 if not candidate["enabled"] else (2 if ports != final_ports or [key["line"] for key in trial["keys"]] != [key["line"] for key in candidate["keys"]] else 1)
                code = self._challenge(transaction)
                self._install(state, trial, ports, "write_trial")
                return self._pending_result(transaction, code)
            except (OSError, Rejected):
                return {**self._rollback(transaction, "SSH应用或回读失败"), "ok": False}

    def confirm(self, transaction_id, code, proof: ConnectionProof):
        with self.lock:
            if not self.fixture:
                return readonly(self.REASON)
            self.expire()
            transaction = self._transaction()
            text(transaction_id, r"[a-f0-9]{32}", 32)
            text(code, r"[a-f0-9]{32}", 32)
            if not transaction or transaction["id"] != transaction_id or transaction["phase"] not in {"trial", "final", "disable"}:
                raise Rejected("SSH事务不存在或不等待确认")
            if not hmac.compare_digest(hashlib.sha256(code.encode()).hexdigest(), transaction["code_hash"]):
                raise Rejected("SSH确认码无效")
            if self._source_revision() != transaction["source_revision"]:
                raise Rejected("CONFIG来源已变化，不能提交SSH事务")
            self._check_sources()
            transport = "https" if transaction["phase"] == "disable" else "ssh"
            if not isinstance(proof, ConnectionProof) or proof.authenticated is not True or proof.transport != transport:
                raise Rejected("缺少独立认证连接证明")
            if proof.boot_id != transaction["boot_id"] or proof.generation != transaction["generation"] or not isinstance(proof.started_mono, (int, float)) or not math.isfinite(proof.started_mono) or not transaction["phase_started"] - 1 < proof.started_mono <= self.clock():
                raise Rejected("旧会话或无效连接不能确认SSH配置")
            text(proof.session_id, r"[a-f0-9]{32}", 32)
            if proof.session_id == transaction["first_session"]:
                raise Rejected("最终确认须建立收口后的新连接")
            if transport == "ssh" and (type(proof.port) is not int or proof.port != transaction["candidate"]["port"] or proof.fingerprint not in transaction["expected"]):
                raise Rejected("新端口或目标公钥认证证明不匹配")
            state = self._state()
            candidate = transaction["candidate"]
            if transport == "ssh":
                for key in candidate["keys"]:
                    if key["fingerprint"] == proof.fingerprint:
                        key["verified"] = True
            final_ports = [candidate["port"]] if candidate["enabled"] else []
            effective_lines = [key["line"] for key in state["effective"]["keys"]]
            final_lines = [key["line"] for key in candidate["keys"]]
            try:
                if transaction["phase"] == "trial" and (state["ports"] != final_ports or effective_lines != final_lines):
                    transaction["first_session"] = proof.session_id
                    transaction["phase"] = "final"
                    code = self._challenge(transaction)
                    self._install(state, candidate, final_ports, "write_final")
                    return self._pending_result(transaction, code)
                self._install(state, candidate, final_ports, "write_final")
                state["committed"] = copy.deepcopy(candidate)
                state["revision"] += 1
                self.store.write("ssh-state.json", state)
                transaction["phase"] = "committed"
                transaction["code_hash"] = ""
                transaction["reason"] = "隔离事务完成；非真实Dropbear验收"
                self.store.write("ssh-transaction.json", transaction)
                return {"ok": True, "fixture": True, "status": "committed", "transaction": self._view(transaction)}
            except (OSError, Rejected):
                return {**self._rollback(transaction, "SSH收口或提交失败"), "ok": False}

    def fixture_confirm(self, transaction_id, code):
        with self.lock:
            if not self.fixture:
                return readonly("模拟连接证明仅限fixture")
            transaction = self._transaction()
            if not transaction or transaction["id"] != transaction_id:
                raise Rejected("SSH fixture transaction not found")
            now = self.clock()
            proof = ConnectionProof("https" if transaction["phase"] == "disable" else "ssh", self.boot_id,
                                    transaction["generation"], secrets.token_hex(16), now,
                                    transaction["candidate"]["port"], transaction["expected"][0], True)
            return self.confirm(transaction_id, code, proof)

    def _rollback(self, transaction, reason):
        if self._source_revision() != transaction["source_revision"]:
            transaction.update(phase="recovery_required", restored=False, reason="CONFIG来源变化，拒绝覆盖外部新内容；需要人工恢复")
            self.store.write("ssh-transaction.json", transaction)
            return {"ok": False, "fixture": True, "restored": False, "transaction": self._view(transaction), "reason": transaction["reason"]}
        try:
            self._fail("rollback")
            old = copy.deepcopy(transaction["old"])
            old["revision"] = max(old["revision"], self._state()["revision"]) + 1
            self._install(old, old["committed"], [old["committed"]["port"]] if old["committed"]["enabled"] else [], "write_restore")
            transaction.update(phase="rolled_back", restored=True, reason=reason, code_hash="")
        except (OSError, Rejected):
            transaction.update(phase="recovery_required", restored=False, reason="SSH回退未能证明完成，需要人工恢复")
        self.store.write("ssh-transaction.json", transaction)
        return {"ok": transaction["restored"], "fixture": True, "restored": transaction["restored"],
                "transaction": self._view(transaction), "reason": transaction["reason"]}

    def rollback(self, transaction_id, confirm):
        with self.lock:
            if not self.fixture:
                return readonly(self.REASON)
            if confirm is not True:
                raise Rejected("SSH回退须明确确认")
            text(transaction_id, r"[a-f0-9]{32}", 32)
            transaction = self._transaction()
            if not transaction or transaction["id"] != transaction_id:
                raise Rejected("SSH recovery transaction not found")
            if transaction["phase"] == "rolled_back":
                return {"ok": True, "fixture": True, "restored": True, "transaction": self._view(transaction), "reason": transaction.get("reason", "")}
            if transaction["phase"] == "committed":
                raise Rejected("SSH事务已提交，回退须重新预览")
            return self._rollback(transaction, "管理员明确回退SSH事务")

    def expire(self):
        with self.lock:
            if not self.fixture:
                return
            transaction = self._transaction()
            if transaction and transaction["phase"] in LIVE_PHASES:
                if transaction["boot_id"] != self.boot_id or transaction["deadline"] <= self.clock():
                    self._rollback(transaction, "SSH事务超时或宿主重启，恢复旧配置")
