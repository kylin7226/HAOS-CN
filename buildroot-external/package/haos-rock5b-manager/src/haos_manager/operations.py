"""Root-broker operation contract. Production is never an implicit fixture.

Only this module's dispatch allowlist is callable by the broker. Auth, transport,
peer verification and request replay belong in the broker. Inventory production
uses only existing public HA CLI and fixed read-only Docker metadata routes. This module does not take a
Supervisor token, arbitrary command, path, URL or Docker request from clients.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import signal
import socket
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

from .auth import atomic_json, password_record, private_json, verify_password
from .cli import listener_config, restore_listener
from .containers import Containers, _gather
from .files import FILE_MUTATIONS, FILE_OPERATIONS, Files
from .hardware import Hardware
from .ssh import SSH
from .ssh_live import LiveSSH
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
        ("host", "info"): ["/usr/bin/ha", "host", "info", "--no-progress", "--raw-json"],
        ("host", "reboot"): ["/usr/bin/ha", "host", "reboot", "--no-progress", "--raw-json"],
        ("host", "shutdown"): ["/usr/bin/ha", "host", "shutdown", "--no-progress", "--raw-json"],
        ("network", "info"): ["/usr/bin/ha", "network", "info", "--no-progress", "--raw-json"],
        ("resolution", "info"): ["/usr/bin/ha", "resolution", "info", "--no-progress", "--raw-json"],
        ("resolution", "healthcheck"): ["/usr/bin/ha", "resolution", "healthcheck", "--no-progress", "--raw-json"],
        ("os", "info"): ["/usr/bin/ha", "os", "info", "--no-progress", "--raw-json"],
        ("os", "swap_info"): ["/usr/bin/ha", "os", "config", "swap", "info", "--no-progress", "--raw-json"],
        ("os", "datadisk_list"): ["/usr/bin/ha", "os", "datadisk", "list", "--no-progress", "--raw-json"],
        ("host", "disks_usage"): ["/usr/bin/ha", "host", "disks", "usage", "--no-progress", "--raw-json"],
        ("mounts", "info"): ["/usr/bin/ha", "mounts", "info", "--no-progress", "--raw-json"],
        ("time", "info"): ["/usr/bin/ha", "time", "info", "--no-progress", "--raw-json"],
        ("jobs", "info"): ["/usr/bin/ha", "jobs", "info", "--no-progress", "--raw-json"],
        ("supervisor", "repair"): ["/usr/bin/ha", "supervisor", "repair", "--no-progress", "--raw-json"],
        ("auth", "list"): ["/usr/bin/ha", "auth", "list", "--no-progress", "--raw-json"],
        ("store", "reload"): ["/usr/bin/ha", "store", "reload", "--no-progress", "--raw-json"],
        ("core", "safe_restart"): ["/usr/bin/ha", "core", "restart", "--safe-mode", "--no-progress", "--raw-json"],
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
    MUTATIONS = {"config.apply", "ssh.apply", "ssh.confirm_disable", "ssh.rollback", "container.adopt", "container.action", "container.rebuild",
                 "container.rollback", "disk.clean", "inventory.refresh", "ota.check", "ota.install", "ota.url_install",
                 "backups.create", "backups.restore", "backups.remove", "service.action", "host.power", "slots.switch",
                 "network.apply", "network.confirm", "repair.check", "repair.apply",
                 "manager.credentials", "manager.listener",
                 "images.clean", "journal.clean", "mirrors.apply", "auth.reset", "core.safe_restart",
                 "store.add", "store.remove", "recorder.apply", "time.sync", "supervisor.recover"} | FILE_MUTATIONS
    BACKUP_SLUG = r"[a-z0-9][a-z0-9_-]{0,79}"
    SERVICE_UNITS = {"docker", "ssh", "ntp"}
    URL_OTA_LIMIT = 2 * 1024 * 1024 * 1024
    URL_OTA_TIMEOUT = 240
    CORE_VERSION = r"[0-9]{4}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]{0,2})(?:b[0-9]{1,3})?"
    OTA_VERSION = r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.[1-9][0-9]{0,5}"
    CORE_OPTIONS = {"boot", "watchdog", "backups_exclude_database", "duplicate_log_file"}
    OTA_BINARY = "/usr/sbin/haos-rock5b-update"
    MANAGER_VERSION = "0.1.0"
    SUPERVISOR_RESTART_WAIT = 20
    NETWORK_ROLLBACK_SECONDS = 120
    DAEMON_JSON = "/etc/docker/daemon.json"
    DAEMON_OVERLAY = "/mnt/overlay/etc/docker/daemon.json"
    RECORDER_CONFIG = "/mnt/data/supervisor/homeassistant/configuration.yaml"
    RECORDER_DB = "/mnt/data/supervisor/homeassistant/home-assistant_v2.db"
    MIRROR_LIMIT = 8
    PREVIEW_TTL = 300

    def __init__(self, state_dir: Path, fixture: bool = False):
        if type(fixture) is not bool:
            raise Rejected("fixture must be an explicit boolean")
        self.fixture = fixture
        self.state_dir = Path(state_dir)
        self.runner = Runner(fixture)
        self.store = Store(self.state_dir, fixture)
        self.host = Host(fixture)
        self.ssh = SSH(self.store, fixture) if fixture else LiveSSH(self.store)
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
        self._network_pending = None
        self._network_previews = {}
        self._mirrors_previews = {}
        self._journal_previews = {}
        self._recorder_previews = {}
        self._fixture_recorder = "default_config:\n"
        self._fixture_journal = 72 * 1024**2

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
                rf"(?m)^\s*(?:-[A-Za-z],\s*)?--{re.escape(option)}\s+(?:string(?:Array)?|uint32|bool)\b", help_text))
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

    async def _apply_host_config(self, changes, revision):
        result = self.host.apply("host", changes, revision)
        if not result.get("ok") or self.fixture:
            return result
        if "ntp_servers" not in changes:
            self.host.commit()
            return result
        try:
            await self.runner.run(["/usr/bin/systemctl", "restart", "systemd-timesyncd.service"], timeout=15)
        except (Rejected, TimeoutError, OSError):
            try:
                self.host.rollback_last()
            except Rejected:
                return {"ok": False, "reason": "systemd-timesyncd restart failed and host rollback incomplete; inspect host files",
                        "rolled_back": False}
            return {"ok": False, "reason": "systemd-timesyncd restart failed; restored previous NTP config",
                    "rolled_back": True}
        self.host.commit()
        return {**result, "effect": f"{result.get('effect', '')}；systemd-timesyncd 已重启"}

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
                self._ui_previews[key] = {"value": value, "revision": preview["revision"]}
                return {**preview, "key": key}
            plan = self._ui_previews.pop(key, None)
            if plan is None or plan["value"] != value:
                raise Rejected("fixed-field apply requires matching unconsumed preview")
            return await self._apply_host_config(changes, plan["revision"])

    async def _services(self):
        if self.fixture:
            core_unavailable = self._scenario in {"ha-offline", "cli-offline", "supervisor-offline"}
            return [{"id": "core", "status": "unavailable" if core_unavailable else "running",
                     "reason": "fixture HA CLI unavailable" if core_unavailable else "fixture HA CLI",
                     "actions": [] if core_unavailable else ["info", "check", "start", "stop", "restart", "update", "options"],
                     "capabilities": [] if core_unavailable else ["version"]},
                    *[{"id": key, "status": "unavailable" if (key == "docker" and self._scenario == "docker-offline") or (key == "supervisor" and self._scenario == "supervisor-offline") else "running" if key != "ssh" else self.ssh.snapshot()["status"],
                       "reason": "fixture only",
                       "actions": ((["restart"] if self._scenario in {"cli-offline", "supervisor-offline"} else ["info", "restart", "update"]) if key == "supervisor"
                                   else ([] if (key == "docker" and self._scenario == "docker-offline") else ["start", "stop", "restart"]))}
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
                if name == "supervisor":
                    actions = ["info", "restart", "update"] if status == "active" else ["restart"]
                elif status in {"unavailable", "unknown"}:
                    actions = []
                else:
                    actions = ["start", "stop", "restart"]
                return {"id": name, "status": status, "reason": "existing systemd unit", "actions": actions}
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
        fields(params, {"target", "action", "version", "slug", "options", "lines", "confirm"}, {"target", "action"})
        target = text(params["target"], r"[a-z]+", 32)
        action = text(params["action"], r"[a-z]+", 32)
        if target == "addon":
            target = "addons"
        allowed = {"target", "action"}
        if (target, action) == ("core", "update") or (target, action) == ("addons", "update"):
            allowed.add("version")
        if target == "addons" and action != "list":
            allowed.add("slug")
        if target == "addons" and action in {"install", "uninstall"}:
            allowed.add("confirm")
        if target == "host" and action in {"reboot", "shutdown"}:
            allowed.add("confirm")
        if action == "options" and target in {"core", "addons"}:
            allowed.add("options")
        if action == "logs" and target in {"core", "addons", "supervisor"}:
            allowed.add("lines")
        fields(params, allowed, {"target", "action"} | ({"slug"} if target == "addons" and action != "list" else set()))
        slug = text(params["slug"], r"[a-z0-9][a-z0-9_-]{0,79}", 80) if "slug" in params else None
        if slug == "self":
            raise Rejected("explicit installed addon slug required")
        version = text(params["version"], self.CORE_VERSION, 32) if "version" in params and target == "core" else None
        if "version" in params and target == "addons":
            version = text(params["version"], r"[0-9A-Za-z][0-9A-Za-z._+-]{0,63}", 64)
        argv = copy.copy(self.HA_ACTIONS.get((target, action)))
        if action == "status" and target in {"core", "supervisor"}:
            argv = self.HA_ACTIONS[(target, "info")].copy()
        if target == "addons":
            if action == "list":
                argv = self._ha_argv("addons")
            elif action in {"info", "status", "start", "stop", "restart", "update", "install", "uninstall"}:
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
        if target == "addons" and action in {"install", "uninstall"} and params.get("confirm") is not True:
            raise Rejected("addon install/uninstall requires explicit confirmation")
        if target == "host" and action in {"reboot", "shutdown"} and params.get("confirm") is not True:
            raise Rejected("host reboot/shutdown requires explicit confirmation")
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
            if target == "host" and action in {"reboot", "shutdown"}:
                return {"ok": True, "fixture": True, "target": target, "action": action, "status": "accepted",
                        "reason": "fixture only; host connection would drop in production"}
            if target in {"host", "network", "resolution", "jobs", "os", "time", "mounts"} and action in {"info", "list", "healthcheck"}:
                return {"ok": True, "fixture": True, "target": target, "action": action, "data": {"fixture": True, "target": target}}
            if target == "supervisor" and action == "repair":
                return {"ok": True, "fixture": True, "target": target, "action": action, "status": "accepted",
                        "reason": "fixture only; no host Supervisor repair executed"}
            if target == "addons" and action in {"install", "uninstall"}:
                return {"ok": True, "fixture": True, "target": target, "action": action,
                        "data": {"slug": slug, "state": "started" if action == "install" else "removed"}}
            return {"ok": True, "fixture": True, "target": target, "action": action,
                    "data": {"state": "running" if action != "stop" else "stopped", **({"version": version} if version else {})}}
        if target == "host" and action in {"reboot", "shutdown"}:
            try:
                await self._cli_data(argv, timeout=15)
            except (Rejected, TimeoutError, OSError):
                return self._unknown("host power request returned no proof; connection may drop, verify after reconnect")
            return {"ok": True, "target": target, "action": action, "status": "accepted",
                    "reason": "host power request accepted; connection may drop; verify after reconnect"}
        async with self._ha_lock:
            if version:
                support = (("core", "update", "version") if target == "core" else ("addons", "update", "version"))
                if not await self._supports(*support):
                    return readonly("installed public CLI does not advertise --version string")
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
                    await self.runner.run(["/usr/bin/systemctl", "reset-failed", "haos-supervisor.service"], timeout=5)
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
            if supervisor_restart:
                deadline = asyncio.get_running_loop().time() + self.SUPERVISOR_RESTART_WAIT
                while True:
                    try:
                        actual = await self._cli_data(info_argv)
                        state = await self._managed_state(target, actual, slug)
                        running = state.get("Running") is True and not state.get("Paused") and not state.get("Restarting")
                        healthy = (state.get("Health") or {}).get("Status") not in {"unhealthy", "starting"}
                        restarted = old_state is None or (
                            state.get("StartedAt") and old_state.get("StartedAt")
                            and state["StartedAt"] != old_state["StartedAt"]
                        )
                        if running and healthy and restarted and actual.get("healthy") is True:
                            self.containers.sample_cache = None
                            return {"ok": True, "target": target, "action": action, "data": self._safe_ha(actual),
                                    "status": state.get("Status", "unknown"),
                                    "reason": "public CLI and actual Engine followup verified"}
                    except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                        pass
                    if asyncio.get_running_loop().time() >= deadline:
                        break
                    await asyncio.sleep(1)
                return self._unknown("Supervisor restart returned but actual readiness not proven within wait window; inspect before retrying",
                                     target=target, action=action)
            if target == "addons" and action == "uninstall":
                try:
                    listing = await self._cli_data(self._ha_argv("addons"))
                    items = listing.get("addons") if isinstance(listing, dict) else None
                    if isinstance(items, list) and all(isinstance(item, dict) and item.get("slug") != slug for item in items):
                        self.containers.sample_cache = None
                        return {"ok": True, "target": target, "action": action, "status": "removed",
                                "reason": "public addon list no longer contains slug"}
                except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                    pass
                return self._unknown("addon uninstall returned but absence from public addon list not proven", target=target, action=action)
            if target == "addons" and action == "install":
                try:
                    listing = await self._cli_data(self._ha_argv("addons"))
                    items = listing.get("addons") if isinstance(listing, dict) else None
                    if isinstance(items, list) and any(isinstance(item, dict) and item.get("slug") == slug for item in items):
                        self.containers.sample_cache = None
                        return {"ok": True, "target": target, "action": action, "status": "installed",
                                "reason": "public addon list contains slug"}
                except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                    pass
                return self._unknown("addon install returned but presence in public addon list not proven", target=target, action=action)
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
                elif action == "start":
                    proven = running and healthy
                elif action == "stop":
                    proven = state.get("Running") is False and not state.get("Restarting")
                elif action == "install":
                    proven = isinstance(actual, dict) and bool(actual.get("slug") or actual.get("name"))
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

    async def _backups(self, action, params):
        if action == "list":
            fields(params, set())
            if self.fixture:
                return {"ok": True, "fixture": True, "backups": [
                    {"slug": "fixture-full", "name": "fixture full", "date": "2026-01-01T00:00:00+00:00", "type": "full", "size": 1024},
                    {"slug": "fixture-partial", "name": "fixture partial", "date": "2026-01-02T00:00:00+00:00", "type": "partial", "size": 512}]}
            if os.geteuid() != 0:
                return readonly("backup list requires the root broker")
            data = await self._cli_data(self._ha_argv("backups"), timeout=15)
            return {"ok": True, "backups": self._safe_ha(data).get("backups", data if isinstance(data, list) else [])}
        if action == "create":
            fields(params, {"name", "confirm", "addons", "folders"}, {"name", "confirm"})
            name = text(params["name"], r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}", 64)
            if params["confirm"] is not True:
                raise Rejected("backup creation requires explicit confirmation")
            addons = params.get("addons", [])
            folders = params.get("folders", [])
            if type(addons) is not list or len(addons) > 32 or type(folders) is not list or len(folders) > 8:
                raise Rejected("invalid backup selection")
            for slug in addons:
                text(slug, r"[a-z0-9][a-z0-9_-]{0,79}", 80)
            for folder in folders:
                if folder not in {"config", "ssl", "addons", "media", "share"}:
                    raise Rejected("unsupported backup folder")
            if self.fixture:
                return {"ok": True, "fixture": True, "status": "created", "slug": "fixture-new",
                        "type": "partial" if addons or folders else "full", "reason": "fixture only"}
            if os.geteuid() != 0:
                return readonly("backup creation requires the root broker")
            argv = self._ha_argv("backups", "new")[:-2] + ["--name", name, "--no-progress", "--raw-json"]
            if addons:
                if not await self._supports("backups", "new", "addons"):
                    return readonly("installed public CLI does not advertise partial addon backups")
                for slug in addons:
                    argv += ["--addons", slug]
            if folders:
                if not await self._supports("backups", "new", "folders"):
                    return readonly("installed public CLI does not advertise partial folder backups")
                for folder in folders:
                    argv += ["--folders", folder]
            try:
                data = await self._cli_data(argv, timeout=60)
            except (Rejected, TimeoutError, OSError):
                return self._unknown("backup creation outcome unknown; inspect backup list before retrying")
            if data.get("request_queued") is True or data.get("job_id") is not None:
                return self._unknown("backup creation queued asynchronously; completion is not success")
            slug = data.get("slug")
            if not isinstance(slug, str) or not re.fullmatch(self.BACKUP_SLUG, slug):
                return self._unknown("backup creation returned without a verifiable backup slug")
            return {"ok": True, "status": "created", "slug": slug, "data": self._safe_ha(data),
                    "type": "partial" if addons or folders else "full"}
        fields(params, {"slug", "confirm"}, {"slug", "confirm"})
        slug = text(params["slug"], self.BACKUP_SLUG, 80)
        if params["confirm"] is not True:
            raise Rejected("backup restore/remove requires explicit confirmation")
        if self.fixture:
            return {"ok": True, "fixture": True, "status": "restored" if action == "restore" else "removed", "slug": slug}
        if os.geteuid() != 0:
            return readonly("backup mutation requires the root broker")
        try:
            data = await self._cli_data(self._ha_argv("backups", action, slug), timeout=60)
        except (Rejected, TimeoutError, OSError):
            return self._unknown("backup mutation outcome unknown; inspect backups and Core state before retrying")
        if data.get("request_queued") is True or data.get("job_id") is not None:
            return self._unknown("backup mutation queued asynchronously; completion is not success")
        if action == "remove":
            try:
                listing = await self._cli_data(self._ha_argv("backups"), timeout=15)
                items = listing.get("backups", []) if isinstance(listing, dict) else []
                if isinstance(items, list) and all(isinstance(item, dict) and item.get("slug") != slug for item in items):
                    return {"ok": True, "status": "removed", "slug": slug}
            except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                pass
            return self._unknown("backup remove returned but absence from backup list not proven")
        return {"ok": True, "status": "restored", "slug": slug, "data": self._safe_ha(data),
                "reason": "public CLI accepted restore; verify Core/addon state before assuming completion"}

    async def _service_action(self, params):
        fields(params, {"name", "action", "confirm"}, {"name", "action", "confirm"})
        name = text(params["name"], r"[a-z]+", 16)
        action = text(params["action"], r"[a-z]+", 16)
        if name not in self.SERVICE_UNITS or action not in {"start", "stop", "restart"}:
            raise Rejected("unsupported service action")
        if params["confirm"] is not True:
            raise Rejected("service action requires explicit confirmation")
        if self.fixture:
            return {"ok": True, "fixture": True, "service": name, "action": action,
                    "status": "active" if action != "stop" else "inactive"}
        if os.geteuid() != 0:
            return readonly("service actions require the root broker")
        unit = self.UNITS[name]
        expected = "inactive" if action == "stop" else "active"
        try:
            await self.runner.run(["/usr/bin/systemctl", action, unit], timeout=30)
        except (Rejected, TimeoutError, OSError):
            return self._unknown("service action failed or timed out; inspect service state before retrying", service=name, action=action)
        deadline = asyncio.get_running_loop().time() + 15
        while True:
            try:
                status = (await self.runner.run(["/usr/bin/systemctl", "show", "--property=ActiveState", "--value", unit], timeout=5)).strip()
                if status == expected:
                    return {"ok": True, "service": name, "action": action, "status": status}
            except (Rejected, TimeoutError, OSError):
                pass
            if asyncio.get_running_loop().time() >= deadline:
                break
            await asyncio.sleep(1)
        return self._unknown("service action returned but expected state not proven", service=name, action=action)

    async def _host_power(self, params):
        fields(params, {"action", "confirm"}, {"action", "confirm"})
        action = text(params["action"], r"[a-z]+", 16)
        if action not in {"reboot", "shutdown"}:
            raise Rejected("unsupported host power action")
        if params["confirm"] is not True:
            raise Rejected("host power action requires explicit confirmation")
        if self.fixture:
            return {"ok": True, "fixture": True, "action": action, "status": "accepted",
                    "reason": "fixture only; host connection would drop in production"}
        if os.geteuid() != 0:
            return readonly("host power action requires the root broker")
        try:
            await self._cli_data(self._ha_argv("host", action), timeout=15)
        except (Rejected, TimeoutError, OSError):
            return self._unknown("host power request returned no proof; connection may drop, verify after reconnect")
        return {"ok": True, "action": action, "status": "accepted",
                "reason": "host power request accepted; connection may drop; verify after reconnect"}

    async def _diagnostics(self, params):
        fields(params, {"section"}, {"section"})
        section = text(params["section"], r"[a-z]+", 24)
        sections = {"host", "network", "resolution", "jobs", "supervisor", "core", "storage", "overview",
                    "os", "mounts", "time"}
        if section not in sections:
            raise Rejected("unsupported diagnostics section")
        if self.fixture:
            return {"ok": True, "fixture": True, "section": section, "data": {"fixture": True, "section": section}}
        targets = [section] if section != "overview" else ["host", "network", "resolution", "jobs", "supervisor", "core", "os", "mounts", "time"]
        data = {}
        async def fetch(name):
            if name == "storage":
                return await self._storage_diagnostics()
            if name == "resolution":
                return await self._diagnostic_cli("resolution", "info")
            argv = self.HA_ACTIONS.get((name, "info"))
            if argv is None:
                return {"unavailable": True}
            return await self._diagnostic_cli(name, "info", argv)
        results = await _gather(*(fetch(name) for name in targets))
        for name, value in zip(targets, results):
            data[name] = value
        return {"ok": True, "section": section, "data": data}

    async def _diagnostic_cli(self, name, action, argv=None):
        try:
            return self._safe_ha(await self._cli_data(argv or self.HA_ACTIONS[(name, action)], timeout=6))
        except (Rejected, TimeoutError, OSError, KeyError, TypeError):
            return {"unavailable": True, "reason": f"public {name} {action} unavailable"}

    async def _storage_diagnostics(self):
        result = {"swap": None, "filesystems": {}, "boot_slots": None, "host": None,
                  "swap_official": None, "datadisk": None, "usage": None, "mounts": None}
        try:
            with Path("/proc/swaps").open() as stream:
                lines = stream.read(8192).splitlines()
            result["swap"] = [line.split()[:4] for line in lines[1:16] if line.strip()]
        except OSError:
            pass
        for mount in ("/", "/mnt/overlay", "/mnt/data"):
            try:
                info = os.statvfs(mount)
                total, free = info.f_blocks * info.f_frsize, info.f_bavail * info.f_frsize
                used = max(0, total - free)
                result["filesystems"][mount] = {"total": total, "free": free, "used": used,
                                                 "used_percent": round(used / total * 100, 1) if total > 0 else None}
            except OSError:
                result["filesystems"][mount] = {"unavailable": True}
        try:
            slots = json.loads(await self.runner.run(["/usr/bin/rauc", "status", "--output-format=json"], timeout=5))
            if isinstance(slots, dict):
                result["boot_slots"] = slots.get("slots")
        except (Rejected, OSError, TimeoutError, ValueError, TypeError):
            pass
        result["host"] = await self._diagnostic_cli("host", "info")
        result["swap_official"] = await self._diagnostic_cli("os", "swap_info")
        result["datadisk"] = await self._diagnostic_cli("os", "datadisk_list")
        result["usage"] = await self._diagnostic_cli("host", "disks_usage")
        result["mounts"] = await self._diagnostic_cli("mounts", "info")
        return result

    @staticmethod
    def _public_https_url(value):
        if not isinstance(value, str) or len(value) > 2048:
            raise Rejected("invalid OTA URL")
        parts = urlsplit(value)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.fragment or parts.port not in (None, 443)):
            raise Rejected("OTA URL must be HTTPS without credentials, fragment or custom port")
        host = parts.hostname.lower().rstrip(".")
        if host == "localhost" or host.endswith((".local", ".internal", ".lan")):
            raise Rejected("OTA URL host is not public")
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None and not literal.is_global:
            raise Rejected("OTA URL address is not public")
        return value, host, literal

    @staticmethod
    async def _resolve_public(host, literal):
        if literal is not None:
            return
        loop = asyncio.get_running_loop()
        try:
            infos = await asyncio.wait_for(loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM), 5)
        except (OSError, TimeoutError) as exc:
            raise Rejected("OTA URL host could not be resolved") from exc
        if not infos:
            raise Rejected("OTA URL host could not be resolved")
        for info in infos:
            try:
                address = ipaddress.ip_address(str(info[4][0]).split("%")[0])
            except ValueError as exc:
                raise Rejected("OTA URL resolved to invalid address") from exc
            if not address.is_global:
                raise Rejected("OTA URL resolves to a non-public address")

    @staticmethod
    def _file_sha256(path):
        digest = hashlib.sha256()
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    async def _rauc_install_file(self, path):
        try:
            proc = await asyncio.create_subprocess_exec(
                "/usr/bin/rauc", "install", path, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
                start_new_session=True)
        except OSError as exc:
            raise Rejected("RAUC installer unavailable") from exc
        tasks = []
        try:
            async with asyncio.timeout(self.URL_OTA_TIMEOUT):
                tasks = [asyncio.create_task(proc.wait())]
                code = await tasks[0]
                if code:
                    raise Rejected("RAUC rejected local OTA bundle")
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

    async def _ota_url(self, params):
        fields(params, {"url", "sha256", "version", "confirm"}, {"url", "sha256", "version", "confirm"})
        url, host, literal = self._public_https_url(params["url"])
        sha256 = text(params["sha256"], r"[0-9a-fA-F]{64}", 64).lower()
        version = self._ota_version(params["version"], stable=False)
        if params["confirm"] is not True:
            raise Rejected("explicit URL OTA confirmation required")
        if self.fixture:
            return {"ok": True, "fixture": True, "status": "installed_pending_reboot", "version": version,
                    "sha256": sha256, "automatic_reboot": False,
                    "reason": "fixture only; shared boot/SPL and data are not covered by A/B rollback"}
        if os.geteuid() != 0:
            return readonly("URL OTA install requires the root broker")
        await self._resolve_public(host, literal)
        fd, temporary = tempfile.mkstemp(prefix=".ota-url-", dir=self.state_dir)
        os.close(fd)
        try:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "/usr/bin/curl", "--fail", "--silent", "--show-error", "--proto", "=https",
                    "--tlsv1.2", "--max-redirs", "0", "--connect-timeout", "15",
                    "--max-time", str(self.URL_OTA_TIMEOUT), "--max-filesize", str(self.URL_OTA_LIMIT),
                    "--output", temporary, url,
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
                    start_new_session=True)
                try:
                    async with asyncio.timeout(self.URL_OTA_TIMEOUT + 10):
                        code = await proc.wait()
                except BaseException:
                    if proc.returncode is None:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    await asyncio.shield(proc.wait())
                    raise
                if code:
                    raise Rejected("OTA download failed; redirects, TLS errors and HTTP failures are rejected")
                size = os.path.getsize(temporary)
                if size <= 0 or size > self.URL_OTA_LIMIT:
                    raise Rejected("OTA download size outside limit")
                digest = await asyncio.to_thread(self._file_sha256, temporary)
                if digest != sha256:
                    raise Rejected("OTA bundle SHA256 mismatch")
                await self._rauc_install_file(temporary)
            except (Rejected, TimeoutError, OSError, ValueError, subprocess.SubprocessError):
                return self._unknown("URL OTA install failed or timed out; inspect RAUC/pending state before retrying",
                                     version=version)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        return {"ok": True, "status": "installed_pending_reboot", "version": version, "sha256": sha256,
                "automatic_reboot": False,
                "reason": "URL bundle installed via RAUC; shared boot/SPL and data are not A/B protected; reboot requires separate explicit action"}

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

    @staticmethod
    def _fw_tool(kind):
        candidates = ("/usr/sbin/fw_printenv", "/usr/bin/fw_printenv") if kind == "get" else (
            "/usr/sbin/fw_setenv", "/usr/bin/fw_setenv")
        for candidate in candidates:
            if Path(candidate).is_file():
                return candidate
        return None

    async def _rauc_status(self):
        raw = json.loads(await self.runner.run(["/usr/bin/rauc", "status", "--output-format=json"], timeout=5))
        if not isinstance(raw, dict):
            raise Rejected("RAUC status schema unavailable")
        slots, booted = [], None
        for item in raw.get("slots", [])[:16]:
            if not isinstance(item, dict) or len(item) != 1:
                continue
            name, info = next(iter(item.items()))
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name) or not isinstance(info, dict):
                continue
            entry = {"name": name}
            for key in ("class", "state", "boot_status", "bootname", "device"):
                value = info.get(key)
                if isinstance(value, str) and len(value) <= 128:
                    entry[key] = value
            if entry.get("state") == "booted" and entry.get("bootname") in ("A", "B"):
                booted = entry["bootname"]
            slots.append(entry)
        raw_booted = raw.get("booted")
        if booted is None and isinstance(raw_booted, str):
            match = re.search(r"(?:^|[^A-Za-z])([AB])(?:\s*\)|$)", raw_booted)
            if match:
                booted = match.group(1)
        compatible = raw.get("compatible")
        primary = raw.get("boot_primary")
        boot_status = raw.get("boot_status")
        return {"compatible": compatible if isinstance(compatible, str) and len(compatible) <= 128 else None,
                "booted": booted,
                "booted_raw": raw_booted if isinstance(raw_booted, str) and len(raw_booted) <= 128 else None,
                "boot_primary": primary if isinstance(primary, str) and len(primary) <= 64 else None,
                "boot_status": boot_status if isinstance(boot_status, str) and len(boot_status) <= 32 else None,
                "slots": slots}

    async def _uboot_bootstate(self):
        tool = self._fw_tool("get")
        if tool is None:
            return {"available": False, "order": None, "attempts": {}, "marked_good": False}
        async def read(name):
            try:
                return (await self.runner.run([tool, "-n", name], timeout=5)).strip()
            except (Rejected, OSError, TimeoutError):
                return None
        order, left_a, left_b = await _gather(read("BOOT_ORDER"), read("BOOT_A_LEFT"), read("BOOT_B_LEFT"))
        attempts = {}
        for slot, value in (("A", left_a), ("B", left_b)):
            if isinstance(value, str) and re.fullmatch(r"[0-9]{1,2}", value):
                attempts[slot] = int(value)
        return {"available": bool(attempts),
                "order": order if isinstance(order, str) and re.fullmatch(r"[AB](?:\s+[AB])?", order) else None,
                "attempts": attempts, "marked_good": False}

    async def _os_info(self):
        try:
            data = await self._cli_data(self.HA_ACTIONS[("os", "info")], timeout=6)
        except (Rejected, OSError, TimeoutError, ValueError, TypeError):
            return {"unavailable": True, "reason": "public ha os info unavailable"}
        def safe(value, limit=128):
            return value if isinstance(value, str) and len(value) <= limit else None
        slots = data.get("boot_slots")
        if isinstance(slots, dict):
            slots = [{"bootname": name, **value} for name, value in slots.items() if isinstance(value, dict)]
        rows = []
        for item in (slots if isinstance(slots, list) else [])[:8]:
            if isinstance(item, dict):
                rows.append({key: safe(item.get(key), 64) for key in ("bootname", "state", "status", "version")})
        return {"version": safe(data.get("version")), "version_pending": safe(data.get("version_pending")),
                "channel": safe(data.get("channel"), 32), "boot_slots": rows}

    async def _slots_status(self):
        status = await self._rauc_status()
        uboot = await self._uboot_bootstate()
        os_info = await self._os_info()
        booted = status["booted"]
        uboot["marked_good"] = bool(booted and uboot["attempts"].get(booted) == 3)
        try:
            await self.ota_runner.run([self.OTA_BINARY, "ready"], timeout=10)
            ready, ready_reason = True, "RAUC 空闲、当前槽已 mark-good、无待重启更新，允许切换"
        except (Rejected, OSError, TimeoutError):
            ready, ready_reason = False, "现有宿主更新门禁未通过（RAUC 忙、当前槽未 mark-good 或已有待重启更新）"
        return {"ok": True, "fixture": False, "status": status, "uboot": uboot, "os_info": os_info,
                "switch_ready": ready, "switch_reason": ready_reason,
                "reason": "只读读取 RAUC、U-Boot 与 ha os info 启动状态；切换会调用公开 HA CLI 重启宿主"}

    @staticmethod
    def _slots_fixture():
        return {"ok": True, "fixture": True,
                "status": {"compatible": "haos-rock5b", "booted": "A", "booted_raw": "A",
                           "boot_primary": "kernel.0", "boot_status": "good",
                           "slots": [{"name": "kernel.0", "class": "kernel", "state": "booted",
                                      "boot_status": "good", "bootname": "A"},
                                     {"name": "kernel.1", "class": "kernel", "state": "inactive",
                                      "boot_status": "good", "bootname": "B"}]},
                "uboot": {"available": True, "order": "A B", "attempts": {"A": 3, "B": 3}, "marked_good": True},
                "os_info": {"version": "18.5.0.3", "version_pending": None, "channel": "stable",
                            "boot_slots": [{"bootname": "A", "state": "booted", "status": "good", "version": "18.5.0.3"},
                                           {"bootname": "B", "state": "inactive", "status": "good", "version": "18.5.dev511013887570001"}]},
                "switch_ready": False, "switch_reason": "隔离演示不读取真实 RAUC / U-Boot 状态",
                "reason": "fixture only; no host boot state is read or changed"}

    async def _slots_switch(self, params):
        fields(params, {"slot", "confirm"}, {"slot", "confirm"})
        slot = text(params["slot"], r"[AB]", 1)
        if params["confirm"] is not True:
            raise Rejected("切换启动槽须显式确认")
        if self.fixture:
            return {"ok": True, "fixture": True, "slot": slot, "status": "accepted",
                    "automatic_reboot": False, "reason": "fixture only; host boot state and connection are unchanged"}
        if os.geteuid() != 0:
            return readonly("启动槽切换需要 root broker")
        set_tool, get_tool = self._fw_tool("set"), self._fw_tool("get")
        if set_tool is None or get_tool is None:
            return readonly("fw_setenv / fw_printenv 不可用，无法切换启动槽")
        try:
            info = await self._slots_status()
        except (Rejected, OSError, TimeoutError, ValueError, TypeError):
            return self._unknown("RAUC / U-Boot 启动状态无法确认；未修改启动顺序，未重启")
        booted = info["status"]["booted"]
        if booted not in ("A", "B"):
            return self._unknown("无法确定当前启动槽；未修改启动顺序，未重启")
        if slot == booted:
            return readonly(f"当前已经从 {slot} 槽启动，无需切换")
        if not info["switch_ready"]:
            return readonly(info["switch_reason"])
        attempts = info["uboot"]["attempts"].get(slot)
        if attempts is None or attempts <= 0:
            return readonly(f"{slot} 槽剩余启动次数不可用或为 0，拒绝切换")
        order = f"{slot} {'A' if slot == 'B' else 'B'}"
        previous = info["uboot"]["order"]
        try:
            await self.runner.run([set_tool, "BOOT_ORDER", order], timeout=10)
            readback = (await self.runner.run([get_tool, "-n", "BOOT_ORDER"], timeout=5)).strip()
        except (Rejected, OSError, TimeoutError):
            return self._unknown("写入 U-Boot 启动顺序失败或回读不可用；请核对 fw_printenv BOOT_ORDER，未执行重启")
        if readback != order:
            return self._unknown("U-Boot 启动顺序回读不一致；请核对 fw_printenv BOOT_ORDER，未执行重启")
        try:
            await self._cli_data(self._ha_argv("host", "reboot"), timeout=15)
        except (Rejected, TimeoutError, OSError):
            return self._unknown(f"启动顺序已设为 {order}，但宿主重启请求未获证明；请核对串口/连接状态，不要重复提交")
        return {"ok": True, "slot": slot, "from": booted, "order": order, "previous_order": previous,
                "status": "accepted", "automatic_reboot": True,
                "reason": "U-Boot 启动顺序已写入并回读确认，宿主重启请求已接受；连接将中断，请重新上线后核对启动槽并确认 mark-good"}

    async def _slot(self):
        try:
            return (await self._rauc_status())["booted"]
        except (Rejected, OSError, TimeoutError, ValueError, TypeError):
            return None

    def _manager_paths(self):
        return self.state_dir.parent / "web" / "config.json", self.state_dir / "admin.json"

    def _manager_info(self):
        if self.fixture:
            return {"username": "admin", "listen": "全部网卡 (0.0.0.0 / ::)", "port": 58765,
                    "protocol": "HTTP", "editable": False}
        config_path, admin_path = self._manager_paths()
        port = 58765
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(config, dict) and type(config.get("port")) is int:
                port = config["port"]
        except (OSError, ValueError, UnicodeError):
            pass
        username = None
        try:
            record = private_json(admin_path)
            if isinstance(record, dict) and isinstance(record.get("username"), str):
                username = record["username"]
        except (OSError, ValueError, TypeError):
            pass
        return {"username": username, "listen": "全部网卡 (0.0.0.0 / ::)", "port": port,
                "protocol": "HTTP", "editable": True}

    async def _manager_credentials(self, params):
        fields(params, {"current_password", "username", "password"}, {"current_password", "username"})
        if self.fixture:
            return readonly("manager credentials are production only")
        current, username, new_password = params.get("current_password"), params.get("username"), params.get("password", "")
        if not all(isinstance(value, str) for value in (current, username, new_password)) or len(current) > 256 or len(new_password) > 256:
            raise Rejected("凭据格式无效")
        admin_path = self.state_dir / "admin.json"
        record = private_json(admin_path)
        if not verify_password(record, record.get("username", ""), current):
            raise Rejected("当前密码无效")
        if new_password:
            if len(new_password) < 12:
                raise Rejected("新密码至少 12 个字符")
            try:
                updated = password_record(username, new_password)
            except ValueError:
                raise Rejected("用户名或密码格式无效") from None
        elif username == record["username"]:
            return {"ok": True, "relogin": True, "username": username}
        else:
            try:
                updated = password_record(username, current)
            except ValueError:
                raise Rejected("用户名格式无效") from None
        atomic_json(admin_path, updated)
        return {"ok": True, "relogin": True, "username": username}

    async def _manager_listener(self, params):
        fields(params, {"port"}, {"port"})
        if self.fixture:
            return readonly("manager listener is production only")
        port = params.get("port")
        try:
            config = listener_config(port)
        except ValueError:
            raise Rejected("监听端口无效或与 HA 冲突") from None
        config_path, _ = self._manager_paths()
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError
            old_config = listener_config(raw.get("port"))
        except (OSError, ValueError, UnicodeError):
            raise Rejected("当前监听配置无效") from None
        try:
            web_user = pwd.getpwnam("haos-manager")
        except KeyError:
            raise Rejected("管理器用户不存在") from None
        try:
            atomic_json(config_path, config, mode=0o640)
            os.chown(config_path, 0, web_user.pw_gid)
            await asyncio.to_thread(restore_listener, config)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            try:
                atomic_json(config_path, old_config, mode=0o640)
                os.chown(config_path, 0, web_user.pw_gid)
                await asyncio.to_thread(restore_listener, old_config)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
            raise Rejected("监听配置写入或重载失败") from None

        async def restart():
            await asyncio.sleep(2)
            try:
                await self.runner.run(["/usr/bin/systemctl", "restart", "haos-manager.socket", "haos-manager.service"], timeout=30)
            except (Rejected, OSError, TimeoutError, ValueError):
                try:
                    atomic_json(config_path, old_config, mode=0o640)
                    os.chown(config_path, 0, web_user.pw_gid)
                    await asyncio.to_thread(restore_listener, old_config)
                    await self.runner.run(["/usr/bin/systemctl", "restart", "haos-manager.socket", "haos-manager.service"], timeout=30)
                except (Rejected, OSError, TimeoutError, ValueError, subprocess.SubprocessError):
                    pass

        asyncio.create_task(restart())
        return {"ok": True, "port": port, "restart_scheduled": True}

    @staticmethod
    def _safe_str(value, limit=128):
        return value if isinstance(value, str) and len(value) <= limit else None

    @staticmethod
    def _network_update_argv(interface, method, address=None, gateway=None, dns=None):
        argv = ["/usr/bin/ha", "network", "update", interface, "--ipv4-method", method,
                "--no-progress", "--raw-json"]
        if method == "static":
            argv += ["--ipv4-address", address]
            if gateway:
                argv += ["--ipv4-gateway", gateway]
            for server in dns or []:
                argv += ["--ipv4-nameserver", server]
        return argv

    @staticmethod
    def _ipv4_address(value, limit=64):
        if isinstance(value, str) and len(value) <= limit:
            return value
        if isinstance(value, list) and value and isinstance(value[0], str) and len(value[0]) <= limit:
            return value[0]
        return None

    def _rollback_params(self, interface, ipv4):
        if not isinstance(ipv4, dict):
            return None
        method = self._safe_str(ipv4.get("method"), 16)
        if method not in ("auto", "static", "disabled"):
            return None
        params = {"interface": interface, "method": method}
        if method == "static":
            address = self._ipv4_address(ipv4.get("address"))
            try:
                ipaddress.IPv4Interface(address)
            except (ValueError, TypeError):
                return None
            params["address"] = address
            gateway = self._safe_str(ipv4.get("gateway"), 64)
            if gateway:
                try:
                    ipaddress.IPv4Address(gateway)
                except ValueError:
                    return None
                params["gateway"] = gateway
            nameservers = ipv4.get("nameservers")
            if isinstance(nameservers, list) and 1 <= len(nameservers) <= 2:
                try:
                    for server in nameservers:
                        ipaddress.IPv4Address(server)
                except (ValueError, TypeError):
                    return None
                params["dns"] = [str(server) for server in nameservers]
        return params

    def _network_pending_snapshot(self):
        pending = self._network_pending
        if not pending:
            return None
        left = max(0, int(pending["deadline"] - time.monotonic()))
        return {"token": pending["token"], "interface": pending["interface"],
                "old_address": pending["old_address"], "new_address": pending["new_address"],
                "seconds_left": left, "last_result": pending.get("last_result")}

    async def _network_status(self):
        pending = self._network_pending_snapshot()
        if self.fixture:
            return {"ok": True, "fixture": True, "interfaces": [{"name": "eth0", "type": "ethernet",
                    "connected": True, "primary": True, "method": "auto", "address": "192.168.1.50/24",
                    "gateway": "192.168.1.1", "nameservers": ["192.168.1.1"]}],
                    "local": [], "pending_confirmation": pending,
                    "reason": "fixture only; no host network is read or changed"}
        official = await self._diagnostic_cli("network", "info")
        local = await self._network()
        rows = []
        for item in (official.get("interfaces", []) if isinstance(official, dict) else [])[:32]:
            if not isinstance(item, dict):
                continue
            name = self._safe_str(item.get("interface") or item.get("name"), 15)
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", name):
                continue
            ipv4 = item.get("ipv4") if isinstance(item.get("ipv4"), dict) else {}
            rows.append({"name": name, "type": self._safe_str(item.get("type"), 32),
                         "connected": item.get("connected"), "primary": item.get("primary"),
                         "method": self._safe_str(ipv4.get("method"), 16),
                         "address": self._ipv4_address(ipv4.get("address")),
                         "gateway": self._safe_str(ipv4.get("gateway"), 64),
                         "nameservers": [self._safe_str(v, 64) for v in (ipv4.get("nameservers") or [])[:4]
                                         if isinstance(v, str) and len(v) <= 64]})
        return {"ok": True, "interfaces": rows, "local": local, "pending_confirmation": pending,
                "official_available": not bool(official.get("unavailable")),
                "reason": "官方 ha network info 与本地 ip -json address；修改须经预览、确认与 120 秒回退保护"}

    async def _network_preview(self, params):
        fields(params, {"interface", "method", "address", "gateway", "dns"}, {"interface", "method"})
        interface = text(params["interface"], r"[A-Za-z0-9_.-]{1,15}", 15)
        method = text(params["method"], r"(?:auto|static|disabled)", 16)
        plan = {"interface": interface, "method": method}
        if method == "static":
            address = text(params.get("address"), r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}/(?:[0-9]|[12][0-9]|3[0-2])", 32)
            try:
                ipaddress.IPv4Interface(address)
            except ValueError as exc:
                raise Rejected("invalid IPv4 CIDR address") from exc
            plan["address"] = address
            if "gateway" in params:
                gateway = text(params["gateway"], r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}", 32)
                try:
                    ipaddress.IPv4Address(gateway)
                except ValueError as exc:
                    raise Rejected("invalid IPv4 gateway") from exc
                plan["gateway"] = gateway
            if "dns" in params:
                dns = params["dns"]
                if type(dns) is not list or not 1 <= len(dns) <= 2:
                    raise Rejected("DNS list must contain 1-2 IPv4 addresses")
                for server in dns:
                    text(server, r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}", 32)
                    try:
                        ipaddress.IPv4Address(server)
                    except ValueError as exc:
                        raise Rejected("invalid IPv4 nameserver") from exc
                plan["dns"] = list(dns)
        elif set(params) - {"interface", "method"}:
            raise Rejected("auto/disabled methods do not accept static address fields")
        if self.fixture:
            return {"ok": True, "fixture": True, "supported": True, "readonly": False,
                    "service": "network", "changes": plan, "revision": "fixture",
                    "requires_new_connection": True, "rollback_seconds": self.NETWORK_ROLLBACK_SECONDS,
                    "reason": "fixture only; no host network change"}
        if os.geteuid() != 0:
            return readonly("网络写入需要 root broker")
        if self._network_pending is not None:
            return readonly("已有待确认的网络变更，请先确认新连接或等待宿主回退")
        status = await self._network_status()
        current = next((item for item in status["interfaces"] if item["name"] == interface), None)
        if current is None:
            return readonly("接口未在官方 ha network info 中发现，拒绝修改")
        rollback = self._rollback_params(interface, {"method": current.get("method"),
                                                     "address": current.get("address"),
                                                     "gateway": current.get("gateway"),
                                                     "nameservers": current.get("nameservers")})
        if rollback is None:
            return readonly("当前接口配置不能构成可回退基准，拒绝修改")
        if not await self._supports("network", "update", "ipv4-method"):
            return readonly("已安装 HA CLI 不支持 ha network update --ipv4-method")
        if method == "static" and not await self._supports("network", "update", "ipv4-address"):
            return readonly("已安装 HA CLI 不支持 ha network update --ipv4-address")
        if method == "static" and "dns" in plan and not await self._supports("network", "update", "ipv4-nameserver"):
            return readonly("已安装 HA CLI 不支持 ha network update --ipv4-nameserver")
        token = secrets.token_urlsafe(24)
        self._network_previews = {key: val for key, val in self._network_previews.items() if val["expires"] > time.monotonic()}
        self._network_previews[token] = {"expires": time.monotonic() + 300, "plan": plan, "rollback": rollback}
        return {"ok": True, "supported": True, "readonly": False, "service": "network",
                "changes": plan, "current": current, "token": token, "ttl": 300,
                "requires_new_connection": True, "rollback_seconds": self.NETWORK_ROLLBACK_SECONDS,
                "effect": "经官方 ha network update 修改接口 IPv4 并启动 120 秒宿主计时回退；须用新连接确认",
                "reason": "静态地址变更可能中断当前网页连接；120 秒内未完成网络确认将由宿主按旧配置回退"}

    async def _network_apply(self, params):
        fields(params, {"token", "confirm"}, {"token", "confirm"})
        token = text(params["token"], r"[A-Za-z0-9_-]{1,100}", 100)
        if params["confirm"] is not True:
            raise Rejected("网络地址变更须显式确认")
        if self.fixture:
            return {"ok": True, "fixture": True, "status": "accepted", "automatic_reboot": False,
                    "reason": "fixture only; host network is unchanged"}
        if os.geteuid() != 0:
            return readonly("网络写入需要 root broker")
        preview = self._network_previews.pop(token, None)
        if preview is None or preview["expires"] <= time.monotonic():
            raise Rejected("网络预览过期、已使用或无效")
        plan, rollback = preview["plan"], preview["rollback"]
        if self._network_pending is not None:
            return readonly("已有待确认的网络变更，请先确认或等待回退")
        try:
            await self._cli_data(self._network_update_argv(**plan), timeout=30)
        except (Rejected, TimeoutError, OSError):
            return self._unknown("网络变更未获证明；请通过串口/本地救援核对当前地址，不要盲目重试")
        confirm_token = secrets.token_urlsafe(24)
        deadline = time.monotonic() + self.NETWORK_ROLLBACK_SECONDS
        self._network_pending = {"token": confirm_token, "deadline": deadline, "interface": plan["interface"],
                                 "old_address": rollback.get("address"), "new_address": plan.get("address"),
                                 "task": None}
        async def rollback_later():
            await asyncio.sleep(self.NETWORK_ROLLBACK_SECONDS)
            if self._network_pending is None or self._network_pending["token"] != confirm_token:
                return
            try:
                await self._cli_data(self._network_update_argv(**rollback), timeout=30)
                self._network_pending["last_result"] = "rolled_back"
            except (Rejected, TimeoutError, OSError):
                self._network_pending["last_result"] = "rollback_failed"
            self._network_pending = None
        self._network_pending["task"] = asyncio.create_task(rollback_later())
        return {"ok": True, "status": "applied", "interface": plan["interface"], "changes": plan,
                "old_address": rollback.get("address"), "new_address": plan.get("address"),
                "pending_confirmation": {"token": confirm_token, "seconds": self.NETWORK_ROLLBACK_SECONDS,
                                         "deadline": time.time() + self.NETWORK_ROLLBACK_SECONDS},
                "reason": "官方 ha network update 已接受；请在 120 秒内用新地址重新连接并确认，否则宿主自动回退旧配置"}

    async def _network_confirm(self, params):
        fields(params, {"token", "confirm"}, {"token", "confirm"})
        token = text(params["token"], r"[A-Za-z0-9_-]{1,100}", 100)
        if params["confirm"] is not True:
            raise Rejected("网络确认须显式确认")
        if self.fixture:
            return {"ok": True, "fixture": True, "status": "confirmed"}
        pending = self._network_pending
        if pending is None or pending["token"] != token:
            raise Rejected("待确认的网络变更不存在或令牌不匹配")
        if pending.get("task") is not None:
            pending["task"].cancel()
        self._network_pending = None
        return {"ok": True, "status": "confirmed", "interface": pending["interface"],
                "reason": "新连接已确认，宿主计时回退已取消"}

    async def _official_versions(self):
        if self.fixture:
            return {"ok": True, "fixture": True,
                    "core": {"version": "2026.12.0", "version_latest": "2026.12.1", "update_available": True},
                    "supervisor": {"version": "2026.12.0", "version_latest": "2026.12.1", "update_available": True},
                    "os": {"version": "18.5.0.3", "version_pending": None},
                    "addons": [{"slug": "core_ssh", "name": "SSH & Web Terminal", "version": "17.0.0",
                                "version_latest": "17.1.0", "update_available": True}],
                    "source": "fixture public HA CLI",
                    "reason": "fixture only; managed Core/addon official versions"}
        async def safe(argv):
            try:
                return self._safe_ha(await self._cli_data(argv, timeout=6))
            except (Rejected, OSError, TimeoutError, ValueError, TypeError):
                return {"unavailable": True}
        core, supervisor, os_data, addons = await _gather(
            safe(self.HA_ACTIONS[("core", "info")]),
            safe(self.HA_ACTIONS[("supervisor", "info")]),
            safe(self.HA_ACTIONS[("os", "info")]),
            safe(self._ha_argv("addons")))
        addon_rows = []
        for item in (addons.get("addons", []) if isinstance(addons, dict) else [])[:8]:
            if not isinstance(item, dict):
                continue
            slug = item.get("slug")
            if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", slug):
                continue
            detail = await safe(self._ha_argv("addons", "info", slug))
            addon_rows.append({"slug": slug, "name": self._safe_str(item.get("name"), 128),
                               "version": self._safe_str(item.get("version"), 64),
                               "version_latest": self._safe_str(detail.get("version_latest"), 64),
                               "update_available": item.get("update_available")})
        return {"ok": True,
                "core": {"version": core.get("version"), "version_latest": core.get("version_latest"),
                         "update_available": core.get("update_available")},
                "supervisor": {"version": supervisor.get("version"), "version_latest": supervisor.get("version_latest"),
                               "update_available": supervisor.get("update_available")},
                "os": {"version": os_data.get("version"), "version_pending": os_data.get("version_pending")},
                "addons": addon_rows, "source": "public HA CLI",
                "reason": "直接读取官方 ha core/addons/supervisor/os info 的 version_latest；受管对象按官方版本更新，独立容器仍须本地已批准 ARM64 digest，不自动拉取可变 tag"}

    async def _repair_status(self):
        if self.fixture:
            return {"ok": True, "fixture": True, "info": {"fixture": True}, "issues": [], "suggestions": [],
                    "source": "fixture public HA resolution CLI"}
        info = await self._diagnostic_cli("resolution", "info")
        issues = self._safe_ha(info.get("issues", [])) if isinstance(info, dict) else []
        suggestions = self._safe_ha(info.get("suggestions", [])) if isinstance(info, dict) else []
        if not isinstance(issues, list):
            issues = []
        if not isinstance(suggestions, list):
            suggestions = []
        rows = []
        for item in issues[:12]:
            if not isinstance(item, dict):
                continue
            rows.append({"issue_id": self._safe_str(item.get("uuid") or item.get("issue_id"), 64),
                         "type": self._safe_str(item.get("type"), 64),
                         "context": self._safe_str(item.get("context"), 64),
                         "reference": self._safe_str(item.get("reference"), 128),
                         "description": self._safe_str(item.get("description") or item.get("title"), 256)})
        fixes = []
        for item in suggestions[:32]:
            if not isinstance(item, dict):
                continue
            fixes.append({"suggestion_id": self._safe_str(item.get("uuid") or item.get("suggestion_id"), 64),
                          "type": self._safe_str(item.get("type"), 64),
                          "context": self._safe_str(item.get("context"), 64),
                          "reference": self._safe_str(item.get("reference"), 128),
                          "auto": item.get("auto"),
                          "title": self._safe_str(item.get("title"), 256),
                          "description": self._safe_str(item.get("description"), 512)})
        return {"ok": True, "info": info, "issues": [row for row in rows if row["issue_id"]],
                "suggestions": [row for row in fixes if row["suggestion_id"]],
                "source": "public ha resolution info"}

    async def _repair_check(self, params):
        fields(params, {"action"}, {"action"})
        action = text(params["action"], r"healthcheck", 16)
        if self.fixture:
            return {"ok": True, "fixture": True, "action": action, "status": "accepted"}
        if os.geteuid() != 0:
            return readonly("修复检查需要 root broker")
        try:
            data = await self._cli_data(self.HA_ACTIONS[("resolution", action)], timeout=30)
        except (Rejected, TimeoutError, OSError):
            return self._unknown("官方修复检查未获证明；请核对 Supervisor 日志")
        return {"ok": True, "action": action, "data": self._safe_ha(data)}

    async def _repair_apply(self, params):
        fields(params, {"suggestion_id", "confirm"}, {"suggestion_id", "confirm"})
        suggestion_id = text(params["suggestion_id"], r"[A-Za-z0-9_-]{4,64}", 64)
        if params["confirm"] is not True:
            raise Rejected("应用修复建议须显式确认")
        if self.fixture:
            return {"ok": True, "fixture": True, "suggestion_id": suggestion_id, "status": "accepted"}
        if os.geteuid() != 0:
            return readonly("应用修复建议需要 root broker")
        argv = ["/usr/bin/ha", "resolution", "suggestion", "apply", suggestion_id,
                "--no-progress", "--raw-json"]
        try:
            data = await self._cli_data(argv, timeout=60)
        except (Rejected, TimeoutError, OSError):
            return self._unknown("修复建议调用未获证明；请核对 Supervisor 修复建议列表与日志")
        return {"ok": True, "suggestion_id": suggestion_id, "status": "applied", "data": self._safe_ha(data),
                "reason": "官方 ha resolution suggestion apply 已返回；请重新读取修复建议核对问题是否消除"}

    def _config_import_status(self):
        if self.fixture:
            return {"usb_present": False, "boot_config_present": False, "config_mount": False,
                    "service_active": False, "warning": None, "readonly": True}
        usb_present = Path("/dev/disk/by-label/CONFIG").exists()
        boot_config_present = Path("/mnt/boot/CONFIG").exists()
        config_mount = False
        try:
            with Path("/proc/mounts").open() as stream:
                for line in stream.read(4096).splitlines():
                    if len(line.split()) > 1 and line.split()[1] == "/mnt/config":
                        config_mount = True
                        break
        except OSError:
            pass
        service_active = False
        try:
            service_active = subprocess.run(
                ["/usr/bin/systemctl", "is-active", "haos-config.service"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, shell=False,
                env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
                check=False).stdout.decode("utf-8", "replace").strip() == "active"
        except (OSError, subprocess.SubprocessError):
            pass
        detected = usb_present or boot_config_present or config_mount or service_active
        return {"usb_present": usb_present, "boot_config_present": boot_config_present,
                "config_mount": config_mount, "service_active": service_active, "readonly": True,
                "warning": ("检测到 CONFIG USB / haos-config 来源：官方导入会在启动或 ha os import 时覆盖 "
                            "/root/.ssh/authorized_keys；缺少 authorized_keys 时还会删除宿主公钥并停止 Dropbear 22222，"
                            "与管理器 LiveSSH 写入冲突。导入前请核对公钥来源。") if detected else None}

    async def _host_extras(self):
        if self.fixture:
            return {"uptime": "3 天 4 小时 5 分钟（fixture）", "slot": "A（fixture）",
                    "network": [{"name": "eth0", "status": "up", "addresses": "192.168.1.50/24",
                                 "gateway": "192.168.1.1", "dns": "192.168.1.1", "source": "fixture"}],
                    "config_import": self._config_import_status()}
        slot, network = await _gather(self._slot(), self._network())
        return {"uptime": self._uptime(), "slot": slot, "network": network,
                "config_import": self._config_import_status()}

    @staticmethod
    def _read_root_file(path, limit, follow=False):
        flags = os.O_RDONLY if follow else os.O_RDONLY | os.O_NOFOLLOW
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_size > limit:
                raise Rejected("unsafe or oversized configuration file")
            return handle.read(limit + 1)

    @staticmethod
    def _write_root_file(path, payload):
        directory = os.path.dirname(path)
        fd, temporary = tempfile.mkstemp(prefix=".pending-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o644)
            os.replace(temporary, path)
            dir_fd = os.open(directory, os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _write_bound_file(path, payload):
        # Bind mounts follow the inode: replace would detach the mounted file.
        fd = os.open(path, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
        with os.fdopen(fd, "wb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0:
                raise Rejected("unsafe bound configuration file")
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

    @staticmethod
    def _mirror_url(value):
        if not isinstance(value, str) or len(value) > 200:
            raise Rejected("invalid mirror URL")
        parts = urlsplit(value)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or parts.path not in {"", "/"}):
            raise Rejected("镜像源必须是公网 https 仓库根地址")
        host = parts.hostname.lower()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", host):
                raise Rejected("invalid mirror hostname")
        else:
            if not address.is_global:
                raise Rejected("mirror IP must be public")
        return "https://" + host + (f":{parts.port}" if parts.port else "")

    @staticmethod
    def _normalized_mirrors(values):
        if type(values) is not list or len(values) > 16:
            raise Rejected("invalid registry-mirrors list")
        result = []
        for value in values:
            if not isinstance(value, str) or len(value) > 200:
                raise Rejected("invalid registry-mirrors entry")
            result.append(value.rstrip("/"))
        return result

    def _daemon_config(self):
        raw = self._read_root_file(self.DAEMON_JSON, 64 * 1024)
        try:
            config = json.loads(raw)
        except ValueError as exc:
            raise Rejected("daemon.json 不是有效 JSON") from exc
        if type(config) is not dict:
            raise Rejected("daemon.json 顶层必须是对象")
        return raw, config

    def _daemon_writable(self):
        try:
            current = os.stat(self.DAEMON_JSON)
            overlay = os.stat(self.DAEMON_OVERLAY)
        except OSError:
            return False
        return (current.st_dev, current.st_ino) == (overlay.st_dev, overlay.st_ino) and overlay.st_uid == 0

    async def _mirrors_status(self):
        if self.fixture:
            mirrors = list(self.containers.engine.mirrors)
            return {"ok": True, "configured": mirrors, "effective": mirrors, "effective_status": "ok",
                    "writable": True, "reason": "fixture 镜像源"}
        try:
            _, config = await asyncio.to_thread(self._daemon_config)
            configured = self._normalized_mirrors(config.get("registry-mirrors", []))
        except (Rejected, OSError):
            return readonly("daemon.json 不可读或格式无效")
        writable = await asyncio.to_thread(self._daemon_writable)
        try:
            info = await self.containers.engine.info()
            effective = self._normalized_mirrors((info.get("RegistryConfig") or {}).get("Mirrors") or [])
            effective_status = "ok"
        except (Rejected, OSError, TimeoutError):
            effective, effective_status = [], "unavailable"
        return {"ok": True, "configured": configured, "effective": effective, "effective_status": effective_status,
                "writable": writable,
                "reason": "写入 overlay 持久化文件并 SIGHUP 热加载" if writable
                else "当前镜像未启用 daemon.json 持久化挂载，换源不可用"}

    async def _mirrors_preview(self, params):
        fields(params, {"mirrors"}, {"mirrors"})
        values = params["mirrors"]
        if type(values) is not list or not 1 <= len(values) <= self.MIRROR_LIMIT:
            raise Rejected("mirrors requires 1..8 https URLs")
        mirrors = []
        for value in values:
            canonical = self._mirror_url(value)
            if canonical not in mirrors:
                mirrors.append(canonical)
        if self.fixture:
            current = list(self.containers.engine.mirrors)
            revision = "fixture"
        else:
            raw, config = await asyncio.to_thread(self._daemon_config)
            if not await asyncio.to_thread(self._daemon_writable):
                return readonly("当前镜像未启用 daemon.json 持久化挂载，换源不可用")
            current = self._normalized_mirrors(config.get("registry-mirrors", []))
            revision = hashlib.sha256(raw).hexdigest()
        token = secrets.token_urlsafe(24)
        self._mirrors_previews[token] = {"mirrors": mirrors, "revision": revision,
                                       "expires": time.monotonic() + self.PREVIEW_TTL}
        return {"ok": True, "token": token, "ttl": self.PREVIEW_TTL, "current": current, "target": mirrors,
                "added": [m for m in mirrors if m not in current],
                "removed": [m for m in current if m not in mirrors]}

    async def _mirrors_apply(self, params):
        fields(params, {"token", "confirm"}, {"token", "confirm"})
        if params["confirm"] is not True:
            raise Rejected("mirrors apply requires explicit confirmation")
        token = text(params["token"], r"[A-Za-z0-9_-]{1,100}", 100)
        plan = self._mirrors_previews.pop(token, None)
        if not plan or plan["expires"] <= time.monotonic():
            raise Rejected("preview expired, consumed or invalid")
        if self.fixture:
            self.containers.engine.mirrors = list(plan["mirrors"])
            return {"ok": True, "configured": plan["mirrors"], "effective": plan["mirrors"], "fixture": True}
        raw, config = await asyncio.to_thread(self._daemon_config)
        if hashlib.sha256(raw).hexdigest() != plan["revision"]:
            raise Rejected("daemon.json changed after preview")
        if not await asyncio.to_thread(self._daemon_writable):
            return readonly("当前镜像未启用 daemon.json 持久化挂载，换源不可用")
        updated = {**config, "registry-mirrors": plan["mirrors"]}
        payload = (json.dumps(updated, indent=4, ensure_ascii=False) + "\n").encode()
        await asyncio.to_thread(self._write_bound_file, self.DAEMON_OVERLAY, payload)

        async def reload_and_read():
            await self.runner.run(["/usr/bin/systemctl", "kill", "--signal=HUP", "docker.service"], timeout=10)
            deadline = asyncio.get_running_loop().time() + 10
            while True:
                try:
                    info = await self.containers.engine.info()
                    effective = self._normalized_mirrors((info.get("RegistryConfig") or {}).get("Mirrors") or [])
                    if effective == plan["mirrors"]:
                        return effective
                except (Rejected, OSError, TimeoutError):
                    pass
                if asyncio.get_running_loop().time() >= deadline:
                    return None
                await asyncio.sleep(1)

        try:
            effective = await reload_and_read()
        except (Rejected, OSError, TimeoutError):
            effective = None
        if effective is not None:
            return {"ok": True, "configured": plan["mirrors"], "effective": effective,
                    "reason": "overlay 持久化写入，SIGHUP 热加载并回读生效值"}
        try:
            await asyncio.to_thread(self._write_bound_file, self.DAEMON_OVERLAY, raw)
            await self.runner.run(["/usr/bin/systemctl", "kill", "--signal=HUP", "docker.service"], timeout=10)
            return {"ok": False, "rolled_back": True,
                    "reason": "新镜像源未在等待窗口内生效；已恢复旧文件并重新加载"}
        except (Rejected, OSError, TimeoutError):
            return {"ok": False, "rolled_back": False,
                    "reason": "新镜像源未生效且旧文件恢复失败；请检查 daemon.json 与 docker 服务"}

    async def _auth_list(self):
        if self.fixture:
            users = [{"username": "kylin", "name": "Kylin", "is_owner": True, "is_active": True, "local_only": True}]
        else:
            data = await self._cli_data(self.HA_ACTIONS[("auth", "list")], timeout=10)
            rows = data.get("users")
            if type(rows) is not list or len(rows) > 64:
                raise Rejected("HA 用户列表不可用")
            users = []
            for row in rows:
                username = text(row["username"], r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", 64)
                name = row.get("name")
                users.append({"username": username, "name": name if isinstance(name, str) and name else username,
                              "is_owner": row.get("is_owner") is True, "is_active": row.get("is_active") is True,
                              "local_only": row.get("local_only") is True})
        return {"ok": True, "users": users}

    async def _auth_reset(self, params):
        fields(params, {"username", "password", "confirm"}, {"username", "password", "confirm"})
        if params["confirm"] is not True:
            raise Rejected("auth reset requires explicit confirmation")
        username = text(params["username"], r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", 64)
        password = params["password"]
        if not isinstance(password, str) or not 8 <= len(password) <= 128 or any(ord(c) < 32 for c in password):
            raise Rejected("密码需为 8..128 位且不含控制字符")
        listing = await self._auth_list()
        if username not in {user["username"] for user in listing["users"]}:
            raise Rejected("HA 用户不存在")
        if self.fixture:
            return {"ok": True, "username": username, "fixture": True, "readback": "fixture 用户仍存在且启用"}
        argv = ["/usr/bin/ha", "auth", "reset", "--username", username, "--password", password,
                "--no-progress", "--raw-json"]
        try:
            await self._cli_data(argv, timeout=20)
        except Rejected:
            raise Rejected("HA CLI 拒绝重置密码；请核对密码策略后重试") from None
        # Password never enters the result, audit or task record (params are not persisted).
        after = await self._auth_list()
        match = next((user for user in after["users"] if user["username"] == username), None)
        if match is None or not match["is_active"]:
            return self._unknown("重置命令已返回，但用户状态回读失败", username=username)
        return {"ok": True, "username": username, "readback": "用户仍存在且启用"}

    async def _core_safe_restart(self, params):
        fields(params, {"confirm"}, {"confirm"})
        if params["confirm"] is not True:
            raise Rejected("safe-mode restart requires explicit confirmation")
        if self.fixture:
            return {"ok": True, "fixture": True, "safe_mode": True, "status": "running"}
        async with self._ha_lock:
            before = await self._cli_data(self.HA_ACTIONS[("core", "info")])
            old_state = await self._managed_state("core", before)
            await self._cli_data(self.HA_ACTIONS[("core", "safe_restart")], timeout=60)
            deadline = asyncio.get_running_loop().time() + 30
            while True:
                try:
                    actual = await self._cli_data(self.HA_ACTIONS[("core", "info")])
                    state = await self._managed_state("core", actual)
                    if (state.get("Running") is True and not state.get("Restarting")
                            and state.get("StartedAt") and old_state.get("StartedAt")
                            and state["StartedAt"] != old_state["StartedAt"]):
                        self.containers.sample_cache = None
                        return {"ok": True, "safe_mode": True, "status": state.get("Status", "unknown"),
                                "reason": "Core 已以安全模式重启并回读运行状态；自定义集成与加载项被禁用"}
                except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                    pass
                if asyncio.get_running_loop().time() >= deadline:
                    break
                await asyncio.sleep(1)
            return self._unknown("安全模式重启已请求，但运行状态未在等待窗口内确认")

    async def _store_list(self):
        if self.fixture:
            repos = [{"name": "Official apps", "slug": "core"}, {"name": "Local apps", "slug": "local"},
                     {"name": "Home Assistant Community Apps", "slug": "a0d7b954"}]
        else:
            data = await self._cli_data(self.HA_ACTIONS[("supervisor", "info")], timeout=10)
            rows = data.get("addons_repositories")
            if type(rows) is not list or len(rows) > 64:
                raise Rejected("加载项仓库列表不可用")
            repos = [{"name": text(row["name"], r"[^\n]{1,120}", 120),
                      "slug": text(row["slug"], r"[a-z0-9][a-z0-9_-]{0,31}", 32)} for row in rows]
        for repo in repos:
            repo["protected"] = repo["slug"] in {"core", "local"}
        return {"ok": True, "repositories": repos}

    @staticmethod
    def _repo_url(value):
        if not isinstance(value, str) or len(value) > 200:
            raise Rejected("invalid repository URL")
        parts = urlsplit(value)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or not parts.path.strip("/")):
            raise Rejected("仓库地址必须是公网 https 地址")
        host = parts.hostname.lower()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+", host):
                raise Rejected("invalid repository hostname")
        else:
            if not address.is_global:
                raise Rejected("repository IP must be public")
        return value

    async def _store_add(self, params):
        fields(params, {"url", "confirm"}, {"url", "confirm"})
        if params["confirm"] is not True:
            raise Rejected("store add requires explicit confirmation")
        url = self._repo_url(params["url"])
        if self.fixture:
            return {"ok": True, "fixture": True, "added": ["fixture0"], "url": url}
        before = {repo["slug"] for repo in (await self._store_list())["repositories"]}
        await self._cli_data(["/usr/bin/ha", "store", "add", url, "--no-progress", "--raw-json"], timeout=60)
        try:
            await self._cli_data(self.HA_ACTIONS[("store", "reload")], timeout=60)
        except (Rejected, TimeoutError, OSError):
            pass  # add 已触发刷新；reload 失败不阻断回读
        after = {repo["slug"] for repo in (await self._store_list())["repositories"]}
        added = sorted(after - before)
        if not added:
            raise Rejected("仓库未新增（可能已存在或 CLI 未接受）")
        return {"ok": True, "added": added, "reason": "仓库列表回读确认新增"}

    async def _store_remove(self, params):
        fields(params, {"slug", "confirm"}, {"slug", "confirm"})
        if params["confirm"] is not True:
            raise Rejected("store remove requires explicit confirmation")
        slug = text(params["slug"], r"[a-z0-9][a-z0-9_-]{0,31}", 32)
        if slug in {"core", "local"}:
            raise Rejected("官方与本地仓库受保护，不能删除")
        if self.fixture:
            return {"ok": True, "fixture": True, "removed": slug}
        before = {repo["slug"] for repo in (await self._store_list())["repositories"]}
        if slug not in before:
            raise Rejected("仓库不存在")
        try:
            await self._cli_data(["/usr/bin/ha", "store", "delete", slug, "--no-progress", "--raw-json"], timeout=30)
        except Rejected:
            raise Rejected("CLI 拒绝删除：仓库可能仍被已安装加载项使用") from None
        after = {repo["slug"] for repo in (await self._store_list())["repositories"]}
        if slug in after:
            return self._unknown("删除命令已返回，但仓库仍在列表中", slug=slug)
        return {"ok": True, "removed": slug, "reason": "仓库列表回读确认移除"}

    def _recorder_read(self):
        if self.fixture:
            content = self._fixture_recorder
        else:
            content = self._read_root_file(self.RECORDER_CONFIG, 1024 * 1024).decode("utf-8")
        lines = content.splitlines()
        days, source, start = 10, "default", None
        for index, line in enumerate(lines):
            if re.fullmatch(r"recorder:[ \t]*", line):
                start = index
                continue
            if re.match(r"recorder:[ \t]*\S", line):
                raise Rejected("recorder 为内联或 !include 配置，不支持自动修改")
            if start is not None and line and line[0] not in " \t#":
                break
            if start is not None:
                match = re.fullmatch(r"[ \t]+purge_keep_days:[ \t]*([0-9]+)[ \t]*", line)
                if match:
                    days, source = int(match.group(1)), "configured"
        return content, days, source, start

    @staticmethod
    def _recorder_render(content, days, start):
        lines = content.splitlines()
        trailing = "\n" if content.endswith("\n") else ""
        if start is None:
            separator = "" if content.endswith("\n") or not content else "\n"
            return content + separator + f"\nrecorder:\n  purge_keep_days: {days}\n"
        for index in range(start + 1, len(lines)):
            line = lines[index]
            if line and line[0] not in " \t#":
                break
            if re.fullmatch(r"[ \t]+purge_keep_days:[ \t]*[0-9]+[ \t]*", line):
                indent = re.match(r"[ \t]+", line).group(0)
                lines[index] = f"{indent}purge_keep_days: {days}"
                return "\n".join(lines) + trailing
        lines.insert(start + 1, f"  purge_keep_days: {days}")
        return "\n".join(lines) + trailing

    def _recorder_db_bytes(self):
        if self.fixture:
            return 393216
        try:
            info = os.stat(self.RECORDER_DB)
            return info.st_size if stat.S_ISREG(info.st_mode) else 0
        except OSError:
            return 0

    async def _recorder_status(self):
        content, days, source, _ = await asyncio.to_thread(self._recorder_read)
        return {"ok": True, "purge_keep_days": days, "source": source,
                "db_bytes": self._recorder_db_bytes(),
                "config_path": self.RECORDER_CONFIG, "db_path": self.RECORDER_DB,
                "reason": "配置值" if source == "configured" else "未显式配置，使用 HA 默认 10 天"}

    async def _recorder_preview(self, params):
        fields(params, {"days"}, {"days"})
        days = integer(params["days"], 1, 365)
        content, current, _, start = await asyncio.to_thread(self._recorder_read)
        token = secrets.token_urlsafe(24)
        self._recorder_previews[token] = {"days": days, "revision": hashlib.sha256(content.encode()).hexdigest(),
                                        "expires": time.monotonic() + self.PREVIEW_TTL}
        return {"ok": True, "token": token, "ttl": self.PREVIEW_TTL, "current": current, "target": days,
                "db_bytes": self._recorder_db_bytes(),
                "reason": "写入 configuration.yaml 后重启 Core 生效；旧文件保留用于失败回滚"}

    async def _recorder_apply(self, params):
        fields(params, {"token", "confirm"}, {"token", "confirm"})
        if params["confirm"] is not True:
            raise Rejected("recorder apply requires explicit confirmation")
        token = text(params["token"], r"[A-Za-z0-9_-]{1,100}", 100)
        plan = self._recorder_previews.pop(token, None)
        if not plan or plan["expires"] <= time.monotonic():
            raise Rejected("preview expired, consumed or invalid")
        content, _, _, start = await asyncio.to_thread(self._recorder_read)
        if hashlib.sha256(content.encode()).hexdigest() != plan["revision"]:
            raise Rejected("configuration.yaml changed after preview")
        updated = self._recorder_render(content, plan["days"], start)
        if self.fixture:
            self._fixture_recorder = updated
            return {"ok": True, "fixture": True, "purge_keep_days": plan["days"], "db_bytes": 393216}
        before_db = self._recorder_db_bytes()
        await asyncio.to_thread(self._write_root_file, self.RECORDER_CONFIG, updated.encode())
        try:
            _, readback, source, _ = await asyncio.to_thread(self._recorder_read)
            if readback != plan["days"] or source != "configured":
                raise Rejected("写入后回读不一致")
            await self._cli_data(self.HA_ACTIONS[("core", "restart")], timeout=60)
            deadline = asyncio.get_running_loop().time() + 30
            while True:
                try:
                    actual = await self._cli_data(self.HA_ACTIONS[("core", "info")])
                    state = await self._managed_state("core", actual)
                    if state.get("Running") is True and not state.get("Restarting"):
                        self.containers.sample_cache = None
                        return {"ok": True, "purge_keep_days": plan["days"],
                                "db_bytes_before": before_db, "db_bytes_after": self._recorder_db_bytes(),
                                "reason": "配置写入并回读，Core 已重启；历史清理按新保留天数在运行中执行"}
                except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                    pass
                if asyncio.get_running_loop().time() >= deadline:
                    break
                await asyncio.sleep(1)
            raise Rejected("Core 重启后运行状态未在等待窗口内确认")
        except (Rejected, TimeoutError, OSError):
            try:
                await asyncio.to_thread(self._write_root_file, self.RECORDER_CONFIG, content.encode())
                await self._cli_data(self.HA_ACTIONS[("core", "restart")], timeout=60)
                return {"ok": False, "rolled_back": True,
                        "reason": "recorder 变更失败；已恢复旧配置并重启 Core"}
            except (Rejected, TimeoutError, OSError):
                return {"ok": False, "rolled_back": False,
                        "reason": "recorder 变更失败且旧配置恢复失败；请检查 configuration.yaml 与 Core"}

    async def _time_sync(self, params):
        fields(params, {"confirm"}, {"confirm"})
        if params["confirm"] is not True:
            raise Rejected("time sync requires explicit confirmation")
        if self.fixture:
            return {"ok": True, "fixture": True, "synchronized": True}
        await self.runner.run(["/usr/bin/systemctl", "restart", "systemd-timesyncd.service"], timeout=15)
        deadline = asyncio.get_running_loop().time() + 15
        while True:
            try:
                value = await self.runner.run(["/usr/bin/timedatectl", "show",
                                               "--property=NTPSynchronized", "--value"], timeout=5)
                if value.strip() == "yes":
                    return {"ok": True, "synchronized": True, "reason": "timesyncd 已重启并回读 NTPSynchronized=yes"}
            except (Rejected, TimeoutError, OSError):
                pass
            if asyncio.get_running_loop().time() >= deadline:
                break
            await asyncio.sleep(1)
        return {"ok": False, "synchronized": False,
                "reason": "timesyncd 已重启，但 15 秒内未确认同步；请检查 NTP 服务器与网络"}

    async def _netcheck(self):
        if self.fixture:
            return {"ok": True, "targets": [
                {"target": "192.168.199.1", "kind": "gateway", "address": "192.168.199.1",
                 "resolved": True, "tcp_ok": True, "latency_ms": 1, "error": ""},
                {"target": "docker.1ms.run", "kind": "mirror", "address": "203.0.113.10",
                 "resolved": True, "tcp_ok": True, "latency_ms": 12, "error": ""}]}
        targets = []
        try:
            output = await self.runner.run(["/sbin/ip", "-json", "route", "show", "default"], timeout=5)
            for route in json.loads(output)[:2]:
                gateway = route.get("gateway")
                if isinstance(gateway, str):
                    targets.append((gateway, "gateway", 53))
        except (Rejected, TimeoutError, OSError, ValueError):
            pass
        try:
            resolv = await asyncio.to_thread(self._read_root_file, "/etc/resolv.conf", 16384, True)
            for line in resolv.decode("utf-8", "replace").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0] == "nameserver":
                    targets.append((parts[1], "dns", 53))
        except (Rejected, OSError):
            pass
        try:
            _, config = await asyncio.to_thread(self._daemon_config)
            for value in self._normalized_mirrors(config.get("registry-mirrors", [])):
                host = urlsplit(value).hostname
                if host:
                    targets.append((host, "mirror", 443))
        except (Rejected, OSError):
            pass
        unique = list(dict.fromkeys(targets))[:12]
        if not unique:
            return {"ok": True, "targets": [], "reason": "未发现网关、DNS 或镜像源检查目标"}

        async def probe(target, kind, port):
            loop = asyncio.get_running_loop()
            address, resolved, error = target, False, ""
            try:
                async with asyncio.timeout(3):
                    infos = await loop.getaddrinfo(target, port, type=socket.SOCK_STREAM)
                address = infos[0][4][0]
                resolved = True
            except (OSError, TimeoutError, IndexError):
                error = "DNS 解析失败"
            tcp_ok, latency = False, -1
            if resolved:
                # TCP probe only against the fixed gateway/DNS/mirror targets above.
                start = loop.time()
                writer = None
                try:
                    async with asyncio.timeout(3):
                        _, writer = await asyncio.open_connection(target, port)
                    latency = int((loop.time() - start) * 1000)
                    tcp_ok = True
                except (OSError, TimeoutError):
                    error = "TCP 连接失败"
                finally:
                    if writer is not None:
                        writer.close()
                        try:
                            await asyncio.wait_for(writer.wait_closed(), 0.5)
                        except (OSError, TimeoutError):
                            pass
            return {"target": target, "kind": kind, "address": address, "resolved": resolved,
                    "tcp_ok": tcp_ok, "latency_ms": latency, "error": error}

        rows = await _gather(*(probe(*target) for target in unique))
        return {"ok": True, "targets": rows}

    async def _supervisor_recover(self, params):
        fields(params, {"confirm"}, {"confirm"})
        if params["confirm"] is not True:
            raise Rejected("supervisor recover requires explicit confirmation")
        expected = {"/hassio_supervisor", *(f"/hassio_{plugin}" for plugin in Containers.PLUGINS)}
        if self.fixture:
            return {"ok": True, "fixture": True, "steps": ["restart", "repair"],
                    "containers": [{"name": name.lstrip("/"), "running": True} for name in sorted(expected)]}
        restarted = await self._ha({"target": "supervisor", "action": "restart"})
        if restarted.get("ok") is not True:
            return {"ok": False, "steps": ["restart"],
                    "reason": "Supervisor 重启未确认就绪：" + str(restarted.get("reason", "未知"))}
        try:
            await self._cli_data(self.HA_ACTIONS[("supervisor", "repair")], timeout=60)
        except (Rejected, TimeoutError, OSError):
            return {"ok": False, "steps": ["restart", "repair"], "reason": "Supervisor repair 执行失败"}
        # 板端实测：Supervisor 重启 + repair 后插件容器重建就绪可超过 30 秒。
        deadline = asyncio.get_running_loop().time() + 120
        while True:
            try:
                items = await self.containers._items()
                # 实机可能不运行可选插件容器（如 multicast），只回读实际存在的系统容器。
                wanted = {"/hassio_supervisor"} | (expected & {item["Name"] for item in items})
                states = {item["Name"]: item["State"].get("Running") is True
                          for item in items if item["Name"] in wanted}
                if len(states) == len(wanted) and all(states.values()):
                    self.containers.sample_cache = None
                    return {"ok": True, "steps": ["restart", "repair"],
                            "containers": [{"name": name.lstrip("/"), "running": True} for name in sorted(states)],
                            "reason": "Supervisor 与实际存在的系统容器运行状态已回读"}
            except (Rejected, TimeoutError, OSError, KeyError, TypeError):
                pass
            if asyncio.get_running_loop().time() >= deadline:
                break
            await asyncio.sleep(2)
        return self._unknown("repair 已执行，但系统容器运行状态未在等待窗口内全部确认", steps=["restart", "repair"])

    async def _journal_usage(self):
        if self.fixture:
            return self._fixture_journal
        output = await self.runner.run(["/usr/bin/journalctl", "--disk-usage"], timeout=10)
        match = re.search(r"take up ([0-9.]+)([KMGT]?)", output)
        if not match:
            raise Rejected("journal 用量输出无法解析")
        scale = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}[match.group(2)]
        return int(float(match.group(1)) * scale)

    async def _journal_status(self):
        return {"ok": True, "usage_bytes": await self._journal_usage()}

    async def _journal_preview(self, params):
        fields(params, {"mode", "value"}, {"mode", "value"})
        mode = text(params["mode"], r"size|time", 8)
        if mode == "size":
            value = integer(params["value"], 32, 4096)
            argv, target = [f"--vacuum-size={value}M"], f"压缩到 {value} MiB 以内"
        else:
            value = integer(params["value"], 1, 90)
            argv, target = [f"--vacuum-time={value}d"], f"仅保留最近 {value} 天"
        usage = await self._journal_usage()
        token = secrets.token_urlsafe(24)
        self._journal_previews[token] = {"argv": argv, "before": usage,
                                       "expires": time.monotonic() + self.PREVIEW_TTL}
        return {"ok": True, "token": token, "ttl": self.PREVIEW_TTL, "usage_bytes": usage, "target": target,
                "reason": "journalctl vacuum 仅清理已归档日志；执行后回读实际用量"}

    async def _journal_clean(self, params):
        fields(params, {"token", "confirm"}, {"token", "confirm"})
        if params["confirm"] is not True:
            raise Rejected("journal clean requires explicit confirmation")
        token = text(params["token"], r"[A-Za-z0-9_-]{1,100}", 100)
        plan = self._journal_previews.pop(token, None)
        if not plan or plan["expires"] <= time.monotonic():
            raise Rejected("preview expired, consumed or invalid")
        if self.fixture:
            self._fixture_journal = max(0, plan["before"] // 2)
            return {"ok": True, "fixture": True, "freed_bytes": plan["before"] - self._fixture_journal,
                    "usage_bytes": self._fixture_journal}
        await self.runner.run(["/usr/bin/journalctl", *plan["argv"]], timeout=60)
        after = await self._journal_usage()
        return {"ok": True, "freed_bytes": max(0, plan["before"] - after), "usage_bytes": after,
                "reason": "vacuum 已执行并回读实际用量"}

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
        ota.url_install: {url:public https, sha256:hex, version, confirm:true}
        backups.list: {}; backups.create: {name, confirm:true, addons?, folders?}
        backups.restore/remove: {slug, confirm:true}
        service.action: {name:docker|ssh|ntp, action:start|stop|restart, confirm:true}
        host.power: {action:reboot|shutdown, confirm:true}
        slots.status: {}; slots.switch: {slot:A|B, confirm:true}
        diagnostics.read: {section:overview|host|network|resolution|jobs|supervisor|core|storage|os|mounts|time}
        network.status: {}; network.preview: {interface, method:auto|static|disabled, address?, gateway?, dns?}
        network.apply: {token, confirm:true}; network.confirm: {token, confirm:true}
        official.versions: {}
        repair.status: {}; repair.check: {action:healthcheck}; repair.apply: {suggestion_id, confirm:true}
        inventory.refresh: {} (internal only; not exposed by the browser broker allowlist)
        container.inspect: {id:full 64hex}
        container.adopt: {id, confirm:true}; container.action: {id, action}
        container.preview: {id, image:approved digest}; rebuild/rollback: {token}
        disk.preview: {ids:[full IDs]}; disk.clean: {token}
        images.list: {}; images.preview: {ids:[sha256:...]}; images.clean: {token}
        journal.status: {}; journal.preview: {mode:size|time, value}; journal.clean: {token, confirm:true}
        mirrors.status: {}; mirrors.preview: {mirrors:[https URLs]}; mirrors.apply: {token, confirm:true}
        auth.list: {}; auth.reset: {username, password, confirm:true}
        core.safe_restart: {confirm:true}
        store.list: {}; store.add: {url, confirm:true}; store.remove: {slug, confirm:true}
        recorder.status: {}; recorder.preview: {days:1..365}; recorder.apply: {token, confirm:true}
        time.sync: {confirm:true}; netcheck.run: {}; supervisor.recover: {confirm:true}
        files.*: named-root file management; see files.Files.handle for per-operation fields
        """
        try:
            text(operation, r"[a-z]+(?:\.[a-z_]+)?", 64)
            if type(params) is not dict:
                raise Rejected("params must be an object")
            if not self.fixture and operation in self.MUTATIONS and os.geteuid() != 0:
                return readonly("mutations require the root broker")
            if operation in FILE_OPERATIONS:
                return await asyncio.to_thread(self.files.handle, operation, params)
            if operation == "ssh.snapshot":
                fields(params, set())
                return await asyncio.to_thread(self.ssh.snapshot) if not self.fixture else self.ssh.snapshot()
            if operation == "ssh.preview":
                fields(params, {"changes"}, {"changes"})
                return await asyncio.to_thread(self.ssh.preview, params["changes"]) if not self.fixture else self.ssh.preview(params["changes"])
            if operation == "ssh.apply":
                fields(params, {"preview_token", "confirm"}, {"preview_token", "confirm"})
                return await asyncio.to_thread(self.ssh.apply, params["preview_token"], params["confirm"]) if not self.fixture else self.ssh.apply(params["preview_token"], params["confirm"])
            if operation == "ssh.confirm_disable":
                if self.fixture:
                    raise Rejected("隔离演示不使用管理员密码确认停用")
                fields(params, {"transaction_id", "code", "password"}, {"transaction_id", "code", "password"})
                return await asyncio.to_thread(self.ssh.confirm_disable, params["transaction_id"], params["code"], params["password"])
            if operation == "ssh.rollback":
                fields(params, {"transaction_id", "confirm"}, {"transaction_id", "confirm"})
                return await asyncio.to_thread(self.ssh.rollback, params["transaction_id"], params["confirm"]) if not self.fixture else self.ssh.rollback(params["transaction_id"], params["confirm"])
            if operation == "manager.credentials":
                return await self._manager_credentials(params)
            if operation == "manager.listener":
                return await self._manager_listener(params)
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
            if self.fixture and self._scenario == "docker-offline" and operation.startswith(("container.", "disk.", "images.")):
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
                ssh = await asyncio.to_thread(self.ssh.snapshot) if not self.fixture else self.ssh.snapshot()
                try:
                    async with asyncio.timeout(8):
                        extras = await self._host_extras()
                except TimeoutError:
                    extras = {"uptime": self._uptime(), "slot": None, "network": []}
                return {"host": {**self.host.snapshot(), **extras, "ssh": ssh}, "services": services,
                        "containers": containers, "hardware": self.hardware.snapshot(),
                        "disks": self.containers.disks(),
                        "settings": {**self.host.settings_snapshot(), "ssh": ssh,
                                     "version": self.MANAGER_VERSION, "manager": self._manager_info()}}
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
                    if service == "host" and not self.fixture:
                        return await self._apply_host_config(params["changes"], params.get("revision"))
                    return adapter.apply(service, params["changes"], params.get("revision"))
            if operation == "inventory.refresh":
                fields(params, set())
                return await self.containers.ensure_inventory(force=True)
            if operation in {"ota.status", "ota.check", "ota.install"}:
                return await self._ota(operation.split(".")[1], params)
            if operation == "ota.url_install":
                return await self._ota_url(params)
            if operation.startswith("backups."):
                return await self._backups(operation.split(".", 1)[1], params)
            if operation == "service.action":
                return await self._service_action(params)
            if operation == "host.power":
                return await self._host_power(params)
            if operation == "slots.status":
                fields(params, set())
                return self._slots_fixture() if self.fixture else await self._slots_status()
            if operation == "slots.switch":
                return await self._slots_switch(params)
            if operation == "diagnostics.read":
                return await self._diagnostics(params)
            if operation == "network.status":
                fields(params, set())
                return await self._network_status()
            if operation == "network.preview":
                return await self._network_preview(params)
            if operation == "network.apply":
                return await self._network_apply(params)
            if operation == "network.confirm":
                return await self._network_confirm(params)
            if operation == "official.versions":
                fields(params, set())
                return await self._official_versions()
            if operation == "repair.status":
                fields(params, set())
                return await self._repair_status()
            if operation == "repair.check":
                return await self._repair_check(params)
            if operation == "repair.apply":
                return await self._repair_apply(params)
            if operation == "ha.action":
                return await self._ha(params)
            if operation == "container.images":
                fields(params, set())
                return self.containers.approved_images()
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
            if operation == "images.list":
                fields(params, set())
                return await self.containers.images_list()
            if operation == "images.preview":
                fields(params, {"ids"}, {"ids"})
                return await self.containers.images_preview(params["ids"])
            if operation == "images.clean":
                fields(params, {"token"}, {"token"})
                return await self.containers.images_clean(params["token"])
            if operation == "journal.status":
                fields(params, set())
                return await self._journal_status()
            if operation == "journal.preview":
                return await self._journal_preview(params)
            if operation == "journal.clean":
                return await self._journal_clean(params)
            if operation == "mirrors.status":
                fields(params, set())
                return await self._mirrors_status()
            if operation == "mirrors.preview":
                return await self._mirrors_preview(params)
            if operation == "mirrors.apply":
                return await self._mirrors_apply(params)
            if operation == "auth.list":
                fields(params, set())
                return await self._auth_list()
            if operation == "auth.reset":
                return await self._auth_reset(params)
            if operation == "core.safe_restart":
                return await self._core_safe_restart(params)
            if operation == "store.list":
                fields(params, set())
                return await self._store_list()
            if operation == "store.add":
                return await self._store_add(params)
            if operation == "store.remove":
                return await self._store_remove(params)
            if operation == "recorder.status":
                fields(params, set())
                return await self._recorder_status()
            if operation == "recorder.preview":
                return await self._recorder_preview(params)
            if operation == "recorder.apply":
                return await self._recorder_apply(params)
            if operation == "time.sync":
                return await self._time_sync(params)
            if operation == "netcheck.run":
                fields(params, set())
                return await self._netcheck()
            if operation == "supervisor.recover":
                return await self._supervisor_recover(params)
            return readonly("unsupported operation")
        except Rejected as exc:
            return {"ok": False, "reason": str(exc), "disabled": True}
        except TimeoutError:
            return {"ok": False, "reason": "operation timed out; inspect state before retrying", "disabled": True}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"ok": False, "reason": "operation unavailable or malformed input/state", "disabled": True}
