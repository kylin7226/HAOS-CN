"""Root-broker operation contract. Production is never an implicit fixture.

Only this module's dispatch allowlist is callable by the broker. Auth, transport,
peer verification and request replay belong in the broker. Inventory production
uses only existing public HA CLI and fixed read-only Docker metadata routes. This module does not take a
Supervisor token, arbitrary command, path, URL or Docker request from clients.
"""
from __future__ import annotations

import asyncio
import copy
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import subprocess

from .containers import Containers, _gather
from .files import FILE_MUTATIONS, FILE_OPERATIONS, Files
from .hardware import Hardware
from .ssh import SSH
from .host import Host, Rejected, Runner, Store, fields, integer, readonly, redact, text


class Operations:
    """Public API: Operations(state_dir: Path, fixture=False); async dispatch."""
    HA_ACTIONS = {
        ("core", "info"): ["/usr/bin/ha", "core", "info", "--no-progress", "--raw-json"],
        ("core", "check"): ["/usr/bin/ha", "core", "check", "--no-progress", "--raw-json"],
        ("core", "start"): ["/usr/bin/ha", "core", "start", "--no-progress", "--raw-json"],
        ("core", "stop"): ["/usr/bin/ha", "core", "stop", "--no-progress", "--raw-json"],
        ("core", "restart"): ["/usr/bin/ha", "core", "restart", "--no-progress", "--raw-json"],
        ("core", "update"): ["/usr/bin/ha", "core", "update", "--no-progress", "--raw-json"],
        ("supervisor", "update"): ["/usr/bin/ha", "supervisor", "update", "--no-progress", "--raw-json"],
        ("supervisor", "info"): ["/usr/bin/ha", "supervisor", "info", "--no-progress", "--raw-json"],
    }
    UNITS = {"supervisor": "haos-supervisor.service", "docker": "docker.service",
             "ssh": "dropbear.service", "ntp": "systemd-timesyncd.service"}
    LOGS = {"host": ["/usr/bin/journalctl", "--no-pager", "--output=short-iso"],
            "kernel": ["/usr/bin/journalctl", "--no-pager", "--output=short-iso", "--dmesg"],
            "supervisor": ["/usr/bin/journalctl", "--no-pager", "--output=short-iso", "--unit=haos-supervisor.service"],
            "docker": ["/usr/bin/journalctl", "--no-pager", "--output=short-iso", "--unit=docker.service"],
            "ssh": ["/usr/bin/journalctl", "--no-pager", "--output=short-iso", "--unit=dropbear.service"],
            "journal": ["/usr/bin/journalctl", "--no-pager", "--output=short-iso"],
            "manager": ["/usr/bin/journalctl", "--no-pager", "--output=short-iso", "--unit=haos-manager.service", "--unit=haos-manager-broker.service"]}
    MUTATIONS = {"config.apply", "ssh.apply", "ssh.rollback", "container.adopt", "container.action", "container.rebuild",
                 "container.rollback", "disk.clean", "inventory.refresh", "ota.check", "ota.install"} | FILE_MUTATIONS
    CORE_VERSION = r"[0-9]{4}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]{0,2})(?:b[0-9]{1,3})?"
    OTA_VERSION = r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.[1-9][0-9]{0,5}"
    CORE_OPTIONS = {"boot", "watchdog", "backups_exclude_database", "duplicate_log_file"}
    OTA_BINARY = "/usr/sbin/haos-rock5b-update"
    MANAGER_VERSION = "0.1.0"
    TLS_CERT = "/mnt/data/haos-manager/web/tls.crt"

    def __init__(self, state_dir: Path, fixture: bool = False):
        if type(fixture) is not bool:
            raise Rejected("fixture must be an explicit boolean")
        self.fixture = fixture
        self.state_dir = Path(state_dir)
        self.runner = Runner(fixture)
        self.store = Store(self.state_dir, fixture)
        self.host = Host(fixture)
        self.ssh = SSH(self.store, fixture)
        self.hardware = Hardware(fixture)
        self.containers = Containers(self.store, fixture)
        self.containers.inventory_source = self._inventory_sources
        self.files = Files(self.state_dir, fixture, store=self.store)
        self.ota_runner = Runner(fixture)
        self.ota_runner.BINARIES = {self.OTA_BINARY}
        self._cli_capabilities = {}
        self._config_lock = asyncio.Lock()
        self._ha_lock = asyncio.Lock()
        self._ui_previews = {}
        self._scenario = "normal"

    async def _cli_data(self, argv, timeout=5):
        output = await self.runner.run(argv, timeout=timeout)
        try:
            result = json.loads(output)
        except ValueError as exc:
            raise Rejected("HA CLI returned invalid JSON") from exc
        if type(result) is not dict or result.get("result") != "ok":
            raise Rejected("HA CLI rejected operation")
        data = result.get("data", {})
        if type(data) is not dict:
            raise Rejected("HA CLI returned invalid data schema")
        return data

    @staticmethod
    def _ha_argv(target, action=None, slug=None):
        argv = ["/usr/bin/ha", target]
        if action is not None:
            argv.append(action)
        if slug is not None:
            argv.append(slug)
        return [*argv, "--no-progress", "--raw-json"]

    async def _inventory_sources(self):
        # The v1 CLI addon list enumerates installed apps, not the store catalog.
        # No token discovery, Docker exec, invented plugins/list or private socket.
        commands = {"supervisor": self.HA_ACTIONS[("supervisor", "info")],
                    "core": self.HA_ACTIONS[("core", "info")],
                    "addons": self._ha_argv("addons"),
                    **{plugin: self._ha_argv(plugin, "info") for plugin in Containers.PLUGINS}}
        async def fetch(key, argv):
            try:
                return await self._cli_data(argv, timeout=4)
            except (Rejected, TimeoutError, OSError):
                raise Rejected(f"public {key} CLI inventory unavailable") from None
        values = await _gather(*(fetch(key, argv) for key, argv in commands.items()))
        return dict(zip(commands, values))

    async def _supports(self, target, action, option):
        key = (target, action, option)
        if self.fixture:
            return True
        if key not in self._cli_capabilities:
            help_text = await self.runner.run(["/usr/bin/ha", target, action, "--help"], timeout=3)
            self._cli_capabilities[key] = bool(re.search(
                rf"(?m)^\s*(?:-[A-Za-z],\s*)?--{re.escape(option)}\s+(?:string|uint32|bool)\b", help_text))
        return self._cli_capabilities[key]

    async def _managed_state(self, target, data, slug=None):
        # State is deliberately absent from public Core/plugin info schemas.
        # Read actual Engine metadata; never mutate managed objects via Docker.
        async with asyncio.timeout(4):
            items = await self.containers._items()
        names = {"core": {"/homeassistant"}, "supervisor": {"/hassio_supervisor"},
                 "addons": {f"/addon_{slug}", f"/app_{slug}"}}
        matches = [item for item in items if item.get("Name") in names[target]]
        if len(matches) != 1:
            raise Rejected("managed Engine state unavailable/ambiguous")
        item = matches[0]
        labels = item["Config"].get("Labels") or {}
        image = item["Config"].get("Image", "")
        version_matches = image.rsplit(":", 1)[-1] == data.get("version")
        # haos-supervisor in HAOS 18.5 starts the version-labelled image as latest.
        if target == "supervisor" and image == "ghcr.io/home-assistant/aarch64-hassio-supervisor:latest":
            version_matches = True
        if (labels.get("io.hass.version") != data.get("version") or not version_matches
                or not re.fullmatch(r"sha256:[a-f0-9]{64}", item.get("Image", ""))):
            raise Rejected("CLI version and Engine state disagree")
        return item["State"]

    @staticmethod
    def _safe_ha(data):
        # Addon options can contain arbitrary secret key names; mask all values.
        def mask(value):
            if isinstance(value, dict):
                return {key: ("***" if key == "options" else mask(item)) for key, item in value.items()}
            if isinstance(value, list):
                return [mask(item) for item in value]
            return value
        return redact(mask(copy.deepcopy(data)))

    @classmethod
    def _ota_version(cls, value, stable=False):
        pattern = cls.OTA_VERSION if stable else r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){1,3}(?:\.dev[0-9]{1,30})?"
        text(value, pattern, 64)
        if any(int(part) > 65535 for part in value.split(".dev")[0].split(".")):
            raise Rejected("OTA version section exceeds helper contract")
        return value

    @staticmethod
    def _unknown(reason, **extra):
        # Do not set ok:true (or ok:false, which Tasks classifies as failure).
        return {"status": "unknown", "reason": reason, **extra}

    async def _field_config(self, operation, params):
        # Narrow compatibility for the fixed-field editor; never an arbitrary
        # service/env setter. Its apply remains bound to a fresh server preview.
        fields(params, {"key", "value"}, {"key", "value"})
        key = text(params["key"], r"[a-z]+(?:\.[a-z_]+){1,2}", 80)
        value = params["value"]
        if not isinstance(value, str) or len(value) > 4096:
            raise Rejected("invalid fixed-field value")
        descriptor = self.host.settings_snapshot()["fields"].get(key)
        if descriptor is None:
            raise Rejected("unsupported configuration field")
        if key not in {"host.hostname", "host.timezone", "host.ntp"}:
            return readonly(descriptor["reason"])
        field = {"host.hostname": "hostname", "host.timezone": "timezone", "host.ntp": "ntp_servers"}[key]
        changes = {field: value.replace(",", " ").split() if key == "host.ntp" else value}
        async with self._config_lock:
            if operation == "config.preview":
                preview = self.host.preview("host", changes)
                if self.fixture:
                    self._ui_previews[key] = {"value": value, "revision": preview["revision"]}
                return {**preview, "key": key}
            if not self.fixture:
                return readonly(self.host.REASONS["host"])
            plan = self._ui_previews.pop(key, None)
            if plan is None or plan["value"] != value:
                raise Rejected("fixed-field apply requires matching unconsumed preview")
            return self.host.apply("host", changes, plan["revision"])

    async def _services(self):
        if self.fixture:
            core_unavailable = self._scenario in {"ha-offline", "cli-offline", "supervisor-offline"}
            return [{"id": "core", "status": "unavailable" if core_unavailable else "running",
                     "reason": "fixture HA CLI unavailable" if core_unavailable else "fixture HA CLI",
                     "actions": [] if core_unavailable else ["info", "check", "start", "stop", "restart", "update", "options"],
                     "capabilities": [] if core_unavailable else ["version"]},
                    *[{"id": key, "status": "unavailable" if (key == "docker" and self._scenario == "docker-offline") or (key == "supervisor" and self._scenario == "supervisor-offline") else "running" if key != "ssh" else self.ssh.snapshot()["status"],
                       "reason": "fixture only", "actions": (["restart"] if self._scenario in {"cli-offline", "supervisor-offline"} else ["info", "restart", "update"]) if key == "supervisor" else []}
                      for key in self.UNITS]]
        async def core_service():
            try:
                async with asyncio.timeout(10):
                    core = await self._cli_data(self.HA_ACTIONS[("core", "info")])
                    state = await self._managed_state("core", core)
                    version = await self._supports("core", "update", "version")
                return {"id": "core", "status": state.get("Status", "unknown"), "version": core.get("version"),
                        "reason": "public HA CLI and Engine readback; HA-managed",
                        "actions": ["info", "check", "start", "stop", "restart", "update", "options"],
                        "capabilities": ["version"] if version else []}
            except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                return {"id": "core", "status": "unavailable", "reason": "HA CLI/Engine status unavailable", "actions": []}

        async def unit_service(name, unit):
            try:
                value = await self.runner.run(["/usr/bin/systemctl", "show", "--property=ActiveState",
                                               "--value", unit], timeout=5)
                status = value.strip()
                if status not in {"active", "inactive", "activating", "deactivating", "failed", "reloading"}:
                    status = "unknown"
                return {"id": name, "status": status, "reason": "existing systemd unit",
                        "actions": ["info", "restart", "update"] if name == "supervisor" and status == "active" else []}
            except (Rejected, TimeoutError):
                return {"id": name, "status": "unavailable", "reason": "systemd unit/status unavailable", "actions": []}
        return await _gather(core_service(), *(unit_service(name, unit) for name, unit in self.UNITS.items()))

    async def _logs(self, params):
        fields(params, {"source", "lines", "filter"}, {"source"})
        source = text(params["source"], r"[a-z]+", 32)
        lines = integer(params.get("lines", 100), 1, 500)
        needle = params.get("filter", "")
        if not isinstance(needle, str) or len(needle) > 128 or any(ord(c) < 32 for c in needle):
            raise Rejected("invalid literal log filter")
        if source not in self.LOGS and source != "core":
            raise Rejected("unsupported log source")
        if self.fixture:
            if source == "core" and self._scenario in {"ha-offline", "cli-offline", "supervisor-offline"}:
                return readonly("fixture Core CLI logs unavailable; host journal remains available")
            output = "2026-01-01T00:00:00Z service ready\n2026-01-01T00:00:01Z token=fixture-hidden\n"
        elif source == "core":
            # CLI may return a large history; Runner caps bytes and duration.
            output = await self.runner.run(["/usr/bin/ha", "core", "logs", f"--lines={lines}", "--no-progress"], timeout=15)
        else:
            output = await self.runner.run([*self.LOGS[source], f"--lines={lines}"], timeout=10)
        raw = redact(output).splitlines()
        truncated = len(raw) > lines
        safe = raw[-lines:]
        # Literal local matching only; never interpolate the filter into argv or regex.
        safe = [row for row in safe if needle in row]
        return {"ok": True, "source": source, "lines": safe, "filter": needle,
                "redacted": True, "truncated": truncated}

    async def _ha(self, params):
        fields(params, {"target", "action", "version", "slug", "options", "lines"}, {"target", "action"})
        target = text(params["target"], r"[a-z]+", 32)
        action = text(params["action"], r"[a-z]+", 32)
        if target == "addon":
            target = "addons"
        allowed = {"target", "action"}
        if (target, action) == ("core", "update"):
            allowed.add("version")
        if target == "addons" and action != "list":
            allowed.add("slug")
        if action == "options" and target in {"core", "addons"}:
            allowed.add("options")
        if action == "logs" and target in {"core", "addons", "supervisor"}:
            allowed.add("lines")
        fields(params, allowed, {"target", "action"} | ({"slug"} if target == "addons" and action != "list" else set()))
        slug = text(params["slug"], r"[a-z0-9][a-z0-9_-]{0,79}", 80) if "slug" in params else None
        if slug == "self":
            raise Rejected("explicit installed addon slug required")
        version = text(params["version"], self.CORE_VERSION, 32) if "version" in params else None
        argv = copy.copy(self.HA_ACTIONS.get((target, action)))
        if action == "status" and target in {"core", "supervisor"}:
            argv = self.HA_ACTIONS[(target, "info")].copy()
        if target == "addons":
            if action == "list":
                argv = self._ha_argv("addons")
            elif action in {"info", "status", "start", "stop", "restart", "update"}:
                argv = self._ha_argv("addons", "info" if action == "status" else action, slug)
            elif action == "options":
                fields(params, allowed, {"target", "action", "slug", "options"})
                if type(params["options"]) is not dict:
                    raise Rejected("addon options must be an object")
                return readonly("CLI 5.6.0 has no addons options command or options-validation command; token/API bypass forbidden")
        if action == "options" and target == "core":
            fields(params, allowed, {"target", "action", "options"})
            options = params["options"]
            fields(options, self.CORE_OPTIONS)
            if not options or any(type(value) is not bool for value in options.values()):
                raise Rejected("Core options require fixed boolean fields")
            argv = self._ha_argv("core", "options")
            argv += [f"--{key.replace('_', '-')}={'true' if options[key] else 'false'}" for key in sorted(options)]
        lines = integer(params.get("lines", 100), 1, 500)
        if action == "logs" and target in {"core", "supervisor", "addons"}:
            argv = self._ha_argv(target, "logs", slug)[:-1] + [f"--lines={lines}"]
        supervisor_restart = (target, action) == ("supervisor", "restart")
        if argv is None and not supervisor_restart:
            return readonly("unsupported public HA CLI command; no OS/Docker bypass or arbitrary CLI arguments")
        if self.fixture and not supervisor_restart and (self._scenario in {"cli-offline", "supervisor-offline"} or self._scenario == "ha-offline" and target == "core"):
            return readonly("fixture HA CLI unavailable; Docker bypass forbidden")
        mutation = action not in {"info", "status", "logs", "list", "check"}
        if not self.fixture and mutation and os.geteuid() != 0:
            return readonly("HA mutations require the root broker")
        if self.fixture:
            if action == "logs":
                return {"ok": True, "lines": ["fixture public HA CLI logs"], "redacted": True}
            if target == "addons" and action == "list":
                return {"ok": True, "fixture": True, "target": target, "action": action, "data": {"addons": [
                    {"name": "SSH & Web Terminal", "slug": "core_ssh", "version": "17.0.0", "state": "started", "update_available": False},
                    {"name": "File editor", "slug": "core_configurator", "version": "5.8.0", "state": "stopped", "update_available": True}]}}
            return {"ok": True, "fixture": True, "target": target, "action": action,
                    "data": {"state": "running" if action != "stop" else "stopped", **({"version": version} if version else {})}}
        async with self._ha_lock:
            if version:
                if not await self._supports("core", "update", "version"):
                    return readonly("installed public Core CLI does not advertise --version string")
                argv += ["--version", version]
            if action == "logs":
                output = await self.runner.run(argv, timeout=10)
                return {"ok": True, "target": target, "action": action,
                        "lines": redact(output).splitlines()[-lines:], "redacted": True}
            if supervisor_restart:
                loaded = await self.runner.run(["/usr/bin/systemctl", "show", "--property=LoadState", "--value", "haos-supervisor.service"], timeout=5)
                if loaded.strip() != "loaded":
                    return readonly("existing haos-supervisor.service is unavailable")
            info_argv = self._ha_argv(target, "info", slug)
            before, old_state = None, None
            if mutation:
                try:
                    before = await self._cli_data(info_argv)
                    old_state = await self._managed_state(target, before, slug)
                except (Rejected, TimeoutError, OSError):
                    if action in {"restart", "update"} and not supervisor_restart:
                        return readonly("pre-action public CLI/Engine state unavailable; refusing unobservable restart/update")
                    # The pre-existing host unit remains a recovery path even
                    # with HA/Docker offline; without a baseline its result must
                    # remain unknown, never a claimed Supervisor readiness.
            desired = version
            if action == "update":
                if target == "supervisor" and before.get("channel") != "stable":
                    return readonly("Supervisor updates require the existing stable channel; arbitrary pins/channel changes forbidden")
                desired = desired or before.get("version_latest")
                if not isinstance(desired, str) or desired == before.get("version"):
                    return readonly("no proven distinct update version")
                if target == "supervisor":
                    text(desired, r"[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,3}", 32)
            try:
                if supervisor_restart:
                    await self.runner.run(["/usr/bin/systemctl", "restart", "haos-supervisor.service"], timeout=60)
                    data = {}
                else:
                    data = await self._cli_data(argv, timeout=60 if mutation else 10)
            except TimeoutError:
                if mutation:
                    return self._unknown("HA command timed out; completion unknown; inspect before retrying")
                raise
            if mutation and (data.get("request_queued") is True or data.get("job_id") is not None
                             or data.get("status") in {"queued", "pending", "running"}):
                return self._unknown("HA request queued asynchronously; completion is not success", target=target, action=action)
            if not mutation:
                if action == "status":
                    try:
                        state = await self._managed_state(target, data, slug)
                        return {"ok": True, "target": target, "data": self._safe_ha(data), "status": state.get("Status", "unknown")}
                    except (Rejected, TimeoutError, OSError):
                        return self._unknown("public info succeeded but actual Engine state unavailable", data=self._safe_ha(data))
                return {"ok": True, "target": target, "action": action, "data": self._safe_ha(data)}
            try:
                actual = await self._cli_data(info_argv)
                state = await self._managed_state(target, actual, slug)
                running = state.get("Running") is True and not state.get("Paused") and not state.get("Restarting")
                healthy = (state.get("Health") or {}).get("Status") not in {"unhealthy", "starting"}
                proven = False
                if action == "update":
                    proven = actual.get("version") == desired and running and healthy
                elif action == "restart":
                    proven = (running and healthy and state.get("StartedAt") and (old_state or {}).get("StartedAt")
                              and state["StartedAt"] != old_state["StartedAt"])
                    if supervisor_restart:
                        proven = proven and actual.get("healthy") is True
                elif action == "start":
                    proven = running and healthy
                elif action == "stop":
                    proven = state.get("Running") is False and not state.get("Restarting")
                elif action == "options":
                    proven = all(actual.get(key) == value for key, value in params["options"].items())
                if proven:
                    self.containers.sample_cache = None
                    return {"ok": True, "target": target, "action": action, "data": self._safe_ha(actual),
                            "status": state.get("Status", "unknown"), "reason": "public CLI and actual Engine followup verified"}
            except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                pass
            return self._unknown("HA request returned but actual completion/readiness not proven; queued requests are not success",
                                 target=target, action=action)

    async def _ota_install(self, version):
        # The existing shell contract requires the exact version on stdin.
        # This is not a general Runner stdin/argv escape hatch. The helper owns
        # /run/supervisor/rock5b-update.lock and RAUC checks; never acquire it here
        # (double-lock deadlocks), use `prepare`, or reboot automatically.
        try:
            proc = await asyncio.create_subprocess_exec(
                self.OTA_BINARY, "install", version, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
                start_new_session=True)
        except OSError as exc:
            raise Rejected("existing Rock 5B OTA helper unavailable") from exc

        async def read(stream):
            chunks, size = [], 0
            while True:
                chunk = await stream.read(16384)
                if not chunk:
                    return b"".join(chunks)
                size += len(chunk)
                if size > Runner.LIMIT:
                    raise Rejected("OTA helper output limit exceeded")
                chunks.append(chunk)

        tasks = []
        try:
            async with asyncio.timeout(270):
                proc.stdin.write((version + "\n").encode("ascii"))
                await proc.stdin.drain()
                proc.stdin.close()
                tasks = [asyncio.create_task(read(proc.stdout)), asyncio.create_task(read(proc.stderr)),
                         asyncio.create_task(proc.wait())]
                _, _, code = await asyncio.gather(*tasks)
                if code:
                    raise Rejected("existing OTA helper failed; inspect update status before retrying")
        except BaseException:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.shield(proc.wait())
            raise

    async def _ota(self, action, params):
        fields(params, {"version", "confirm"} if action == "install" else set(),
               {"version", "confirm"} if action == "install" else set())
        version = None
        if action == "install":
            version = self._ota_version(params["version"], stable=True)
            if params["confirm"] is not True:
                raise Rejected("explicit host OS install confirmation required")
        if not self.fixture and os.geteuid() != 0:
            return readonly("existing OTA helper requires the root broker")
        if self.fixture:
            return {"ok": True, "fixture": True, "status": "installed_pending_reboot" if version else "no_eligible_update",
                    "data": {"reboot_pending_version": version}, "automatic_reboot": False,
                    "reason": "fixture only; shared boot/SPL and data are not covered by A/B rollback"}
        if action == "install":
            try:
                await self._ota_install(version)
            except (TimeoutError, Rejected, OSError, ValueError, subprocess.SubprocessError):
                return self._unknown("OTA install outcome unknown; inspect RAUC/pending status, never auto-retry/reboot")
        try:
            output = await self.ota_runner.run([self.OTA_BINARY, "check" if action == "check" else "status"], timeout=60 if action == "check" else 5)
            data = json.loads(output)
            if (type(data) is not dict or data.get("status") not in {"update_available", "no_eligible_update"}
                    or not isinstance(data.get("checked_at"), str)):
                raise Rejected("existing OTA status schema unavailable")
            self._ota_version(data["current_version"])
            candidate = data.get("candidate")
            if data["status"] == "update_available":
                if (type(candidate) is not dict or candidate.get("schema") != 1
                        or candidate.get("board") != "rock5b" or candidate.get("channel") != "stable"
                        or candidate.get("compatible") != "haos-rock5b"):
                    raise Rejected("existing OTA candidate schema unavailable")
                self._ota_version(candidate["version"], stable=True)
            elif candidate is not None:
                raise Rejected("inconsistent OTA candidate status")
            pending = data.get("reboot_pending_version")
            if pending is not None:
                self._ota_version(pending, stable=True)
            if action == "install" and pending != version:
                return self._unknown("OTA helper returned but same-boot installed pending version not proven; do not retry blindly")
            return {"ok": True, "data": self._safe_ha(data), "status": "installed_pending_reboot" if action == "install" else data["status"],
                    "automatic_reboot": False, "shared_lock": "/run/supervisor/rock5b-update.lock",
                    "reason": "existing verified host OTA contract; reboot requires separate explicit action; shared boot/SPL and data are not A/B protected"}
        except (Rejected, OSError, TimeoutError, ValueError, KeyError, TypeError):
            if action == "install":
                return self._unknown("OTA install returned but status readback unavailable; inspect RAUC/pending state")
            raise Rejected("existing OTA status/check unavailable; no successful check/status evidence")

    @staticmethod
    def _uptime():
        try:
            with Path("/proc/uptime").open() as stream:
                seconds = int(float(stream.read(64).split()[0]))
        except (OSError, ValueError, IndexError):
            return None
        days, rest = divmod(seconds, 86400)
        hours, rest = divmod(rest, 3600)
        parts = ([f"{days} 天"] if days else []) + ([f"{hours} 小时"] if hours else []) + [f"{rest // 60} 分钟"]
        return " ".join(parts)

    @staticmethod
    def _default_gateway():
        try:
            with Path("/proc/net/route").open() as stream:
                lines = stream.read(4096).splitlines()
        except OSError:
            return None
        for line in lines[1:]:
            columns = line.split()
            if len(columns) >= 3 and columns[1] == "00000000":
                try:
                    return str(ipaddress.IPv4Address(int(columns[2], 16).to_bytes(4, "little")))
                except ValueError:
                    return None
        return None

    @staticmethod
    def _resolv_dns():
        try:
            with Path("/etc/resolv.conf").open() as stream:
                content = stream.read(4096)
        except OSError:
            return None
        servers = [parts[1] for line in content.splitlines()
                   if (parts := line.split()) and parts[0] == "nameserver" and len(parts) >= 2]
        return ", ".join(servers[:4]) or None

    async def _network(self):
        try:
            data = json.loads(await self.runner.run(["/sbin/ip", "-json", "address", "show"], timeout=5))
        except (Rejected, OSError, TimeoutError, ValueError, TypeError):
            return []
        if not isinstance(data, list):
            return []
        gateway, dns = self._default_gateway(), self._resolv_dns()
        rows = []
        for item in data[:64]:
            if not isinstance(item, dict):
                continue
            name = item.get("ifname")
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", name):
                continue
            addresses = [f"{entry['local']}/{entry.get('prefixlen')}" for entry in item.get("addr_info", [])
                         if isinstance(entry, dict) and entry.get("local")]
            rows.append({"name": name, "status": str(item.get("operstate") or "unknown").lower(),
                         "addresses": ", ".join(addresses) or None, "gateway": gateway,
                         "dns": dns, "source": "ip -json address"})
        return rows

    async def _slot(self):
        # Read-only RAUC status; the booted slot schema is not board-verified, so
        # any unexpected shape degrades to N/A rather than a guessed slot.
        try:
            data = json.loads(await self.runner.run(["/usr/bin/rauc", "status", "--output-format=json"], timeout=5))
        except (Rejected, OSError, TimeoutError, ValueError, TypeError):
            return None
        slot = data.get("booted") if isinstance(data, dict) else None
        return slot if isinstance(slot, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", slot) else None

    async def _tls(self):
        if self.fixture:
            return {"fingerprint": "fixture", "expires_at": "fixture"}
        try:
            output = await self.runner.run(["/usr/bin/openssl", "x509", "-in", self.TLS_CERT,
                                            "-noout", "-fingerprint", "-sha256", "-enddate"], timeout=5)
            fingerprint = expires = None
            for line in output.splitlines():
                key, _, value = line.partition("=")
                if key.strip().lower() == "sha256 fingerprint":
                    fingerprint = value.strip()
                elif key.strip() == "notAfter":
                    expires = value.strip()
            return {"fingerprint": fingerprint, "expires_at": expires}
        except (Rejected, OSError, TimeoutError, ValueError, TypeError, AttributeError):
            return None

    async def _host_extras(self):
        if self.fixture:
            return {"uptime": "3 天 4 小时 5 分钟（fixture）", "slot": "A（fixture）",
                    "network": [{"name": "eth0", "status": "up", "addresses": "192.168.1.50/24",
                                 "gateway": "192.168.1.1", "dns": "192.168.1.1", "source": "fixture"}]}
        slot, network = await _gather(self._slot(), self._network())
        return {"uptime": self._uptime(), "slot": slot, "network": network}

    async def dispatch(self, operation: str, params: dict) -> dict:
        """Bounded structured errors; all mutations require a root production broker.

        snapshot/state.snapshot: {}
        logs.read: {source, lines?:1..500, filter?:literal}
        config.preview: {service, changes:{fixed fields}}
        config.apply: {service, changes, revision?:preview revision}
        ha.action: {target:core|supervisor|addon|addons, action:fixed allowlist,
                    version?:Core update only, slug?:explicit addon, options?:fixed Core booleans,
                    lines?:logs only 1..500}; addon options are unsupported/readonly
        ota.status/check: {}; ota.install: {version:four-section stable, confirm:true}
        inventory.refresh: {} (internal only; not exposed by the browser broker allowlist)
        container.inspect: {id:full 64hex}
        container.adopt: {id, confirm:true}; container.action: {id, action}
        container.preview: {id, image:approved digest}; rebuild/rollback: {token}
        disk.preview: {ids:[full IDs]}; disk.clean: {token}
        files.*: named-root file management; see files.Files.handle for per-operation fields
        """
        try:
            text(operation, r"[a-z]+(?:\.[a-z]+)?", 64)
            if type(params) is not dict:
                raise Rejected("params must be an object")
            if not self.fixture and operation in self.MUTATIONS and os.geteuid() != 0:
                return readonly("mutations require the root broker")
            if operation in FILE_OPERATIONS:
                return await asyncio.to_thread(self.files.handle, operation, params)
            if operation == "ssh.snapshot":
                fields(params, set())
                return self.ssh.snapshot()
            if operation == "ssh.preview":
                fields(params, {"changes"}, {"changes"})
                return self.ssh.preview(params["changes"])
            if operation == "ssh.apply":
                fields(params, {"preview_token", "confirm"}, {"preview_token", "confirm"})
                return self.ssh.apply(params["preview_token"], params["confirm"])
            if operation == "ssh.rollback":
                fields(params, {"transaction_id", "confirm"}, {"transaction_id", "confirm"})
                return self.ssh.rollback(params["transaction_id"], params["confirm"])
            if operation == "demo.sshproof":
                fields(params, {"transaction_id", "code"}, {"transaction_id", "code"})
                return self.ssh.fixture_confirm(params["transaction_id"], params["code"])
            if operation == "demo.scenario":
                fields(params, {"name"}, {"name"})
                if not self.fixture:
                    return readonly("scenario control is fixture only")
                if params["name"] not in {"normal", "ha-offline", "cli-offline", "supervisor-offline", "docker-offline", "rebuild-failure", "uninitialized", "login"}:
                    raise Rejected("unsupported fixture scenario")
                self._scenario = params["name"]
                return {"ok": True, "fixture": True, "scenario": self._scenario}
            if self.fixture and self._scenario == "docker-offline" and operation.startswith(("container.", "disk.")):
                return readonly("fixture Docker unavailable; no host fallback")
            if operation in {"snapshot", "state.snapshot"}:
                fields(params, set())
                if self.fixture and self._scenario == "docker-offline":
                    services = await self._services()
                    containers = [{"id": "docker", "status": "unavailable", "readonly": True,
                                   "reason": "fixture Docker unavailable"}]
                else:
                    # Docker/HA failures cannot accumulate per-container timeouts
                    # ahead of the host snapshot. Both independent branches are bounded.
                    try:
                        async with asyncio.timeout(16):
                            services, containers = await _gather(self._services(), self.containers.snapshot())
                    except TimeoutError:
                        services = [{"id": "core", "status": "unavailable", "actions": [],
                                     "reason": "service snapshot deadline exceeded"}]
                        containers = [{"id": "docker", "status": "unavailable", "readonly": True,
                                       "reason": "Docker snapshot deadline exceeded; host snapshot remains available"}]
                ssh = self.ssh.snapshot()
                try:
                    async with asyncio.timeout(8):
                        extras, tls = await _gather(self._host_extras(), self._tls())
                except TimeoutError:
                    extras, tls = {"uptime": self._uptime(), "slot": None, "network": []}, None
                return {"host": {**self.host.snapshot(), **extras, "ssh": ssh}, "services": services,
                        "containers": containers, "hardware": self.hardware.snapshot(),
                        "disks": self.containers.disks(),
                        "settings": {**self.host.settings_snapshot(), "ssh": ssh,
                                     "version": self.MANAGER_VERSION, "tls": tls}}
            if operation == "logs.read":
                return await self._logs(params)
            if operation in {"config.preview", "config.apply"}:
                if "key" in params:
                    return await self._field_config(operation, params)
                allowed = {"service", "changes"} | ({"revision"} if operation == "config.apply" else set())
                fields(params, allowed, {"service", "changes"})
                service = text(params["service"], r"[a-z]+", 32)
                if type(params["changes"]) is not dict:
                    raise Rejected("changes must be an object")
                if service == "ssh":
                    return readonly("SSH修改仅通过独立事务接口，不允许普通配置绕过确认与回退")
                adapter = self.hardware if service in {"cpu", "gpu", "fan", "mpp"} else self.host
                async with self._config_lock:
                    if operation == "config.preview":
                        return adapter.preview(service, params["changes"])
                    return adapter.apply(service, params["changes"], params.get("revision"))
            if operation == "inventory.refresh":
                fields(params, set())
                return await self.containers.ensure_inventory(force=True)
            if operation in {"ota.status", "ota.check", "ota.install"}:
                return await self._ota(operation.split(".")[1], params)
            if operation == "ha.action":
                return await self._ha(params)
            if operation == "container.inspect":
                fields(params, {"id"}, {"id"})
                return await self.containers.inspect(params["id"])
            if operation == "container.adopt":
                fields(params, {"id", "confirm"}, {"id", "confirm"})
                return await self.containers.adopt(params["id"], params["confirm"])
            if operation == "container.action":
                fields(params, {"id", "action"}, {"id", "action"})
                return await self.containers.action(params["id"], params["action"])
            if operation == "container.preview":
                fields(params, {"id", "image"}, {"id", "image"})
                return await self.containers.preview(params["id"], params["image"])
            if operation in {"container.rebuild", "container.rollback", "disk.clean"}:
                fields(params, {"token"}, {"token"})
                method = {"container.rebuild": self.containers.rebuild,
                          "container.rollback": self.containers.rollback, "disk.clean": self.containers.disk_clean}[operation]
                if self.fixture and self._scenario == "rebuild-failure" and operation == "container.rebuild":
                    self.containers.engine.fail_next["create"] = 1
                return await method(params["token"])
            if operation == "disk.preview":
                fields(params, {"ids"}, {"ids"})
                return await self.containers.disk_preview(params["ids"])
            return readonly("unsupported operation")
        except Rejected as exc:
            return {"ok": False, "reason": str(exc), "disabled": True}
        except TimeoutError:
            return {"ok": False, "reason": "operation timed out; inspect state before retrying", "disabled": True}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"ok": False, "reason": "operation unavailable or malformed input/state", "disabled": True}
