"""Execute fixed Supervisor contracts with mocked platform dependencies."""

import ast
import asyncio
from contextlib import ExitStack, asynccontextmanager, suppress
from datetime import timedelta
import fcntl
import functools
import hashlib
import importlib.util
import inspect
import json
import linecache
import logging
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import textwrap
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

from supervisor_ota_contract import COMMIT, SELECTIONS, SHA256, SOURCES

ROOT = Path(__file__).resolve().parents[2]
BOARD = ROOT / "buildroot-external/board/radxa/rock5b"
OVERLAY = BOARD / "rootfs-overlay"
LIBRARY = OVERLAY / "usr/lib/haos-rock5b-update"
PUBLIC_SOURCE = Path("/tmp/haos-ota-public-research") / f"supervisor-{COMMIT}"
OFFICIAL_INDEX = "https://version.home-assistant.io/{channel}.json"
BASE_URL = "http://rock5b-ota"
CURRENT = "18.5.0.1"
TARGET = "18.5.0.2"
BUNDLE = bytes(range(256)) + b"\x00synthetic binary OTA fixture\xff"


def compatible_grammar(source):
    # Lower Python 3.14 multi-exception syntax for CI Python 3.12.
    return re.sub(r"(?m)^(\s*)except (\w+(?:, \w+)+):", r"\1except (\2):", source)


def selected_source(source, class_name, names):
    tree = ast.parse(compatible_grammar(source))
    cls = next(node for node in tree.body
               if isinstance(node, ast.ClassDef) and node.name == class_name)
    lines = source.splitlines(keepends=True)
    blocks = []
    for node in cls.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            start = min([node.lineno] + [item.lineno for item in node.decorator_list])
            blocks.append(textwrap.dedent("".join(lines[start - 1:node.end_lineno])))
    if {node.name for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in names} != set(names):
        raise AssertionError(f"Incomplete pinned contract: {class_name}")
    return "\n".join(blocks)


def contract_sources():
    result = {}
    for filename, (name, members) in SELECTIONS.items():
        frozen = selected_source(SOURCES[filename], name, members)
        if hashlib.sha256(frozen.encode()).hexdigest() != SHA256[filename]:
            raise AssertionError(f"Offline preimage differs from {COMMIT}: {filename}")
        public = PUBLIC_SOURCE / filename
        if os.environ.get("ROCK5B_SUPERVISOR_CONTRACT_OFFLINE") != "1" and public.is_file():
            actual = selected_source(public.read_text(), name, members)
            if actual != frozen:
                raise AssertionError(f"Public/fallback contract mismatch: {filename}")
            frozen = actual
        result[filename] = "class " + name + ":\n" + textwrap.indent(frozen, "    ")
    return result


class VersionError(ValueError):
    pass


@functools.total_ordering
class NumericVersion:
    """Third-party AwesomeVersion double for numeric/unknown values used here."""

    def __init__(self, value):
        self.value = str(value)
        self.parts = tuple(map(int, self.value.split("."))) if re.fullmatch(r"\d+(?:\.\d+)*", self.value) else None

    @property
    def major(self):
        return self.parts[0] if self.parts else None

    def __str__(self):
        return self.value

    def __eq__(self, other):
        return isinstance(other, NumericVersion) and self.value == other.value

    def __lt__(self, other):
        if not isinstance(other, NumericVersion):
            other = NumericVersion(other)
        if self.parts is None or other.parts is None:
            raise VersionError("Not a numeric version")
        return self.parts + (0,) * (4 - len(self.parts)) < other.parts + (0,) * (4 - len(other.parts))


class ContractError(Exception):
    def __init__(self, *args, **kwargs):
        super().__init__(*args)


class ClientError(Exception):
    pass


class DBusError(ContractError):
    pass


class HassOSUpdateError(ContractError):
    pass


class HassOSJobError(ContractError):
    pass


class UpdaterError(ContractError):
    pass


def constants(*names):
    return NS(**{name: name for name in names})


JobCondition = constants("HAOS", "HEALTHY", "INTERNET_SYSTEM", "RUNNING", "SUPERVISOR_UPDATED",
                         "ARCHITECTURE_SUPPORTED", "HOME_ASSISTANT_CORE_SUPPORTED", "OS_SUPPORTED")
JobConcurrency = constants("REJECT")
JobThrottle = constants("THROTTLE")


class FakeJob:
    def __init__(self, **options):
        self.options = options
        self.running = None

    def __call__(self, method):
        @functools.wraps(method)
        async def wrapper(obj, *args, **kwargs):
            inspect.signature(method).bind(obj, *args, **kwargs)
            for condition in self.options["conditions"]:
                if condition in obj.blocked_conditions:
                    raise self.options["on_condition"]("Blocked job condition", condition)
            if self.running and not self.running.done():
                if self.options.get("detach"):
                    return self.running
                raise self.options["on_condition"]("REJECT concurrency")

            async def execute():
                obj.events.append("job-enter:" + self.options["name"])
                try:
                    return await method(obj, *args, **kwargs)
                finally:
                    if self.options["name"] == "os_manager_update":
                        obj.assert_lock_held()
                    obj.events.append("job-exit:" + self.options["name"])

            if self.options.get("detach"):
                self.running = asyncio.create_task(execute())
                return self.running
            self.running = asyncio.current_task()
            try:
                return await execute()
            finally:
                self.running = None

        wrapper.job_options = self.options
        return wrapper


def fake_api_process(method):
    @functools.wraps(method)
    async def wrapper(obj, request):
        return await method(obj, request)
    return wrapper


async def fake_api_validate(schema, request):
    # Schema/aiohttp adapter only; APIOS.update itself is the pinned original.
    body = dict(await request.json())
    if "version" in body:
        body["version"] = NumericVersion(body["version"])
    return body


def module(name, **attributes):
    result = ModuleType(name)
    result.__dict__.update(attributes)
    return result


def official_data():
    names = ("supervisor", "cli", "dns", "audio", "observer", "multicast")
    data = {name: "2026.12.1" for name in names}
    data.update(channel="stable", homeassistant={"qemuarm-64": "2026.12.2"},
                ota="https://official.invalid/{version}/{board}.raucb",
                hassos={"rock5b": "19.0"}, **{"hassos-upgrade": {"18": "18.99", "19": "19.0"}})
    data["images"] = {name: "ghcr.io/home-assistant/{arch}-" + name for name in names}
    data["images"]["core"] = "ghcr.io/home-assistant/{machine}-homeassistant"
    return data


class Response:
    def __init__(self, status=200, *, value=None, body=None, headers=None, error=None):
        self.status, self.value, self.error = status, value, error
        self.body = json.dumps(value).encode() if body is None else body
        self.headers = {} if headers is None else headers
        self.chunks = [self.body[:7], self.body[7:31], self.body[31:]]
        self.content = NS(read=self.read_chunk)
        self.exited = False

    async def read_chunk(self, size):
        assert size == 1048576
        while self.chunks:
            chunk = self.chunks.pop(0)
            if chunk:
                return chunk
        return b""

    async def json(self):
        if self.error:
            raise self.error
        return self.value

    async def read(self):
        return self.body


class Session:
    def __init__(self, events):
        self.events, self.calls = events, []
        self.local_depth = self.local_closed = 0
        self.version = Response(value={"version": TARGET})
        self.index = Response(value=official_data())
        self.bundle = Response(body=BUNDLE, headers={"Content-Length": str(len(BUNDLE)),
                                                    "X-Rock5b-SHA256": hashlib.sha256(BUNDLE).hexdigest()})
        self.ready = Response(value={})

    async def __aenter__(self):
        assert self.local_depth == 0
        self.local_depth = 1
        return self

    async def __aexit__(self, *args):
        self.local_depth = 0
        self.local_closed += 1

    @asynccontextmanager
    async def get(self, url, **options):
        assert url.startswith(BASE_URL) if self.local_depth else url == OFFICIAL_INDEX.format(channel="stable")
        self.calls.append((url, options))
        self.events.append("get:" + url)
        if url == OFFICIAL_INDEX.format(channel="stable"):
            response = self.index
        else:
            assert url.startswith(BASE_URL), "No real network or official OTA download permitted"
            assert options["allow_redirects"] is False
            if url == BASE_URL + "/version":
                response = self.version
            elif url == BASE_URL + "/ready":
                response = self.ready
            else:
                response = self.bundle
        try:
            if isinstance(response, BaseException):
                raise response
            yield response
        finally:
            if isinstance(response, Response):
                response.exited = True


class Rauc:
    boot_slot = "A"
    last_error = "synthetic install failure"

    def __init__(self, harness):
        self.h = harness
        self.installs = []
        self.listening = False
        self.started = asyncio.Event()
        self.gate = asyncio.Event()
        self.pause = False
        self.error = None
        self.completed = (0,)
        self.wait_started = asyncio.Event()
        self.wait_gate = asyncio.Event()
        self.pause_wait = False

    @asynccontextmanager
    async def signal_completed(self):
        self.h.assert_lock_held()
        self.listening = True
        self.h.events.append("signal-open")
        try:
            yield self
        finally:
            self.h.assert_lock_held()
            self.listening = False
            self.h.events.append("signal-close")

    async def install(self, path):
        assert self.listening, "Original signal-before-install order changed"
        assert path == self.h.external / f"hassos-{TARGET}.raucb"
        assert (self.h.base / path.name).read_bytes() == BUNDLE
        self.h.assert_lock_held()
        self.installs.append(path)
        self.h.events.append("install")
        self.started.set()
        if self.pause:
            await self.gate.wait()
        self.h.assert_lock_held()
        if self.error:
            raise self.error

    async def wait_for_signal(self):
        self.h.assert_lock_held()
        self.h.events.append("signal-wait")
        self.wait_started.set()
        if self.pause_wait:
            await self.wait_gate.wait()
        self.h.assert_lock_held()
        return self.completed

    async def update(self):
        self.h.assert_lock_held()
        self.h.events.append("rauc-refresh")


class Harness:
    def __init__(self, *, install=True):
        self.stack = ExitStack()
        self.base = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="rock5b-supervisor-TEST-")))
        self.external = self.base / "host-visible-tmp"
        self.lock = self.base / "shared.lock"
        self.events, self.saved, self.issues = [], [], []
        self.outputs = []
        self.notifications = []
        self.session = Session(self.events)
        self.rauc = Rauc(self)
        self.auto_updates = self.reboots = 0
        self.listeners, self.removed = [], []
        self.supervisor = NS(connectivity=True, need_update=False,
                             auto_update_supervisor=self.auto_update,
                             request_connectivity_check=lambda: self.events.append("connectivity-check"))
        self.homeassistant = NS(version=NumericVersion("2026.12.0"), websocket=NS(
            supervisor_update_event=self.notifications.append))
        self.bus = NS(register_event=self.register_listener, remove_listener=self.removed.append)
        attrs = {"ATTR_" + name.upper(): name for name in (
            "audio", "cli", "dns", "hassos_unrestricted", "hassos_upgrade", "homeassistant",
            "image", "multicast", "observer", "ota", "supervisor", "channel", "version",
            "version_latest", "version_pending", "update_available", "board", "boot", "data_disk",
            "boot_slots", "state", "status")}
        attrs["URL_HASSIO_VERSION"] = OFFICIAL_INDEX
        self.local_transports = []
        aiohttp = module("aiohttp", ClientError=ClientError, ClientTimeout=lambda **kwargs: NS(**kwargs),
                         UnixConnector=lambda *, path: NS(path=path), ClientSession=self.local_session)
        awesome = module("awesomeversion", AwesomeVersion=NumericVersion, AwesomeVersionException=VersionError)
        namespace = dict(attrs, aiohttp=aiohttp, AwesomeVersion=NumericVersion,
                         AwesomeVersionException=VersionError, Path=Path, partial=functools.partial,
                         _LOGGER=logging.getLogger("rock5b.contract"), Job=FakeJob,
                         JobCondition=JobCondition, JobConcurrency=JobConcurrency, JobThrottle=JobThrottle,
                         HassOSUpdateError=HassOSUpdateError, HassOSJobError=HassOSJobError,
                         HassOSUpdateAlreadyInstalledError=ContractError,
                         HassOSUpdatePendingRebootError=ContractError, DBusError=DBusError,
                         UpdaterError=UpdaterError, UpdaterJobError=ContractError, suppress=suppress,
                         timedelta=timedelta, json=json, CoreState=constants("RUNNING", "STARTUP"),
                         BusEvent=constants("SUPERVISOR_CONNECTIVITY_CHANGE"), asyncio=asyncio,
                         IssueType=constants("REBOOT_REQUIRED"), ContextType=constants("SYSTEM"),
                         SuggestionType=constants("EXECUTE_REBOOT"),
                         api_process=fake_api_process, api_validate=fake_api_validate, SCHEMA_VERSION=object(),
                         LANDINGPAGE=NumericVersion("landingpage"),
                         CORE_VERSION_PENDING_MIN_VERSION=NumericVersion("2026.8.0.dev202607250310"),
                         # These numeric Core versions avoid the dev/stable threshold edge.
                         version_is_new_enough=lambda current, minimum: current.parts[:3] >=
                         tuple(map(int, str(minimum).split(".")[:3])))
        for filename, source in contract_sources().items():
            executable = "from __future__ import annotations\n" + compatible_grammar(source)
            code_path = f"<supervisor-contract-{id(self)}-{COMMIT}/{filename}>"
            # Supply real source to inspect.getsource without mocking the fingerprint.
            linecache.cache[code_path] = (len(executable), None, executable.splitlines(True), code_path)
            self.stack.callback(linecache.cache.pop, code_path, None)
            exec(compile(executable, code_path, "exec"), namespace)
        self.OSManager, self.Updater, self.APIOS = (namespace[name] for name in ("OSManager", "Updater", "APIOS"))
        self.original_update, self.original_reload = self.OSManager.update, self.Updater.reload
        self.original_load, self.original_fetch = self.Updater.load, self.Updater.fetch_data
        self.original_properties = {name: getattr(self.Updater, name) for name in (
            "version_hassos", "version_hassos_unrestricted", "upgrade_map_hassos", "ota_url")}
        self.manager, self.updater, self.api = self.OSManager(), self.Updater(), self.APIOS()
        for obj in (self.manager, self.updater, self.api):
            obj.sys_os, obj.sys_updater = self.manager, self.updater
            obj.sys_dbus = NS(rauc=self.rauc)
            obj.sys_config = NS(path_tmp=self.base, path_extern_tmp=self.external)
            obj.sys_websession, obj.sys_run_in_executor = self.session, self.executor
            obj.sys_supervisor, obj.sys_homeassistant = self.supervisor, self.homeassistant
            obj.sys_bus, obj.sys_core = self.bus, NS(state="RUNNING")
            obj.sys_resolution = NS(create_issue=self.create_issue)
            obj.sys_host = NS(control=NS(reboot=self.reboot))
            obj.sys_machine, obj.sys_arch = "qemuarm-64", NS(supervisor="aarch64")
            obj.events, obj.blocked_conditions = self.events, set()
            obj.assert_lock_held = self.assert_lock_held
        self.manager._version, self.manager._version_pending = NumericVersion(CURRENT), None
        self.manager._board, self.manager._os_name, self.manager._slots = "rock5b", "haos", None
        self.manager.datadisk = NS(disk_used_id="synthetic-disk")
        self.updater._data = dict(channel="stable", image={}, hassos_unrestricted=NumericVersion("19.0"),
                                  hassos_upgrade={"18": "18.99", "19": "19.0"},
                                  ota="https://stale-official.invalid/{version}.raucb")
        self.updater._connectivity_listener = None
        self.updater.save_data = self.save_data
        package = module("supervisor")
        package.__path__ = []
        modules = {"aiohttp": aiohttp, "awesomeversion": awesome, "supervisor": package,
                   "supervisor.const": module("supervisor.const", **attrs),
                   "supervisor.exceptions": module("supervisor.exceptions", HassOSUpdateError=HassOSUpdateError),
                   "supervisor.os": module("supervisor.os"),
                   "supervisor.os.manager": module("supervisor.os.manager", OSManager=self.OSManager),
                   "supervisor.updater": module("supervisor.updater", Updater=self.Updater)}
        self.stack.enter_context(patch.dict("sys.modules", modules))
        spec = importlib.util.spec_from_file_location("rock5b_contract_runtime", LIBRARY / "runtime.py")
        self.runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runtime)
        self.stack.enter_context(patch.object(self.runtime.LOGGER, "disabled", True))
        self.stack.enter_context(patch.object(namespace["_LOGGER"], "disabled", True))
        self.production_lock = self.runtime.LOCK
        self.runtime.LOCK = str(self.lock)
        if install:
            self.runtime.install()
            get_url = self.OSManager._get_download_url
            download = self.OSManager._download_raucb

            @functools.wraps(get_url)
            def traced_url(manager, version):
                self.events.append("url")
                return get_url(manager, version)

            @functools.wraps(download)
            async def traced_download(manager, url, path, version=None):
                self.events.append("download")
                await download(manager, url, path, version)
                self.events.append("validated")

            self.OSManager._get_download_url, self.OSManager._download_raucb = traced_url, traced_download

    def local_session(self, *, connector, trust_env):
        assert connector.path == self.runtime.SOCKET
        assert trust_env is False
        self.local_transports.append(connector.path)
        return self.session

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stack.close()

    def assert_lock_held(self):
        with self.lock.open("a") as other:
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            raise AssertionError("Host-shared flock released before original Job finished")

    def assert_lock_free(self):
        with self.lock.open("a") as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)

    async def executor(self, function, *args):
        if isinstance(function, functools.partial) and function.func.__name__ == "unlink":
            self.assert_lock_held()
            self.events.append("cleanup")
        result = function(*args)
        if getattr(function, "__name__", None) == "open" and args == ("wb",):
            self.outputs.append(result)
        return result

    def create_issue(self, *args, **kwargs):
        self.assert_lock_held()
        self.events.append("issue")
        self.issues.append((args, kwargs))

    async def save_data(self):
        self.saved.append(json.loads(json.dumps(self.updater._data, default=str)))

    async def auto_update(self):
        self.auto_updates += 1

    async def reboot(self):
        self.reboots += 1

    def register_listener(self, event, callback):
        listener = NS(event=event, callback=callback)
        self.listeners.append(listener)
        return listener

    def independent_tool(self, command):
        # Execute the real independent tool through its flock, stopping there.
        # id/jq are dependency doubles; curl/rauc must never be reached. No key read.
        bindir = self.base / "bin"
        bindir.mkdir(exist_ok=True)
        helper = '#!/bin/sh\ncase "${0##*/}" in id) printf "0\\n";; jq) exit 0;; *) exit 97;; esac\n'
        for name in ("id", "jq", "curl", "rauc", "busctl"):
            path = bindir / name
            path.write_text(helper)
            path.chmod(0o755)
        release = self.base / "os-release"
        release.write_text(f'ID=haos\nVARIANT_ID=rock5b\nVERSION_ID={CURRENT}\n')
        source = (OVERLAY / "usr/sbin/haos-rock5b-update").read_text()
        for old, new in (("os_release=/usr/lib/os-release", f"os_release={release}"),
                         ("state=/mnt/data/rock5b-update", f"state={self.base}/state"),
                         ("lock=/run/supervisor/rock5b-update.lock", f"lock={self.lock}")):
            assert old in source
            source = source.replace(old, new)
        args = [command] + ([TARGET] if command == "install" else [])
        return subprocess.run(["sh", "-c", source, "TEST-host-tool", *args],
                              env={**os.environ, "PATH": f"{bindir}:/usr/bin:/bin"},
                              input="", text=True, capture_output=True, timeout=5)


class SupervisorContractTests(unittest.TestCase):
    def test_exact_offline_preimages_and_public_source_if_present(self):
        self.assertEqual(len(contract_sources()), 3)
        with patch.dict(os.environ, {"ROCK5B_SUPERVISOR_CONTRACT_OFFLINE": "1"}):
            self.assertEqual(len(contract_sources()), 3)

    def test_original_job_contract_and_wrapped_signatures(self):
        with Harness() as h:
            expected = {"name": "os_manager_update", "conditions": [JobCondition.HAOS, JobCondition.HEALTHY,
                        JobCondition.INTERNET_SYSTEM, JobCondition.RUNNING, JobCondition.SUPERVISOR_UPDATED],
                        "on_condition": HassOSJobError, "concurrency": JobConcurrency.REJECT}
            self.assertEqual(h.original_update.job_options, expected)
            self.assertIs(h.OSManager.update.__wrapped__, h.original_update)
            self.assertIs(h.Updater.reload.__wrapped__, h.original_reload)
            self.assertEqual(tuple(inspect.signature(h.OSManager.update).parameters), ("self", "version"))
            self.assertEqual(tuple(inspect.signature(h.original_update.__wrapped__).parameters), ("self", "version"))
            self.assertEqual(h.original_update.__wrapped__.__name__, "update")
            self.assertTrue(h.original_fetch.job_options["detach"])
            self.assertEqual(h.original_fetch.job_options["throttle_period"], timedelta(seconds=30))
            self.assertIs(h.Updater.load, h.original_load)
            self.assertIs(h.Updater.fetch_data, h.original_fetch)

    def test_changed_contract_fails_install_without_official_fallback(self):
        cases = [("Updater", "reload"), ("OSManager", "update"), ("OSManager", "_get_download_url"),
                 ("OSManager", "_download_raucb")]
        cases += [("Updater", name) for name in ("version_hassos", "version_hassos_unrestricted",
                                                 "upgrade_map_hassos", "ota_url")]
        for class_name, name in cases:
            with self.subTest(member=name), Harness(install=False) as h:
                cls = getattr(h, class_name)
                setattr(cls, name, lambda self, changed_required_parameter: None)
                before = h.OSManager.update
                with self.assertRaisesRegex(RuntimeError, "Unsupported Supervisor"):
                    h.runtime.install()
                self.assertIs(h.OSManager.update, before)
                self.assertNotIn("_rock5b_runtime", h.OSManager.__dict__)
                self.assertEqual(h.session.calls, [])
        with Harness() as h, self.assertRaises(RuntimeError):
            h.runtime.install()
        with Harness(install=False) as h:
            original = inspect.getsource(inspect.unwrap(h.original_update))
            changed = original.replace("await self.sys_dbus.rauc.install(ext_ota)",
                                       "await self.sys_dbus.rauc.install(int_ota)")
            self.assertNotEqual(changed, original)
            source = "from __future__ import annotations\n" + textwrap.dedent(changed)
            code_path = "<unreviewed-supervisor-update-body>"
            linecache.cache[code_path] = (len(source), None, source.splitlines(True), code_path)
            h.stack.callback(linecache.cache.pop, code_path, None)
            namespace = dict(inspect.unwrap(h.original_update).__globals__)
            exec(compile(source, code_path, "exec"), namespace)
            h.OSManager.update = namespace["update"]
            with self.assertRaisesRegex(RuntimeError, "Unreviewed Supervisor"):
                h.runtime.install()
            self.assertNotIn("_rock5b_runtime", h.OSManager.__dict__)
            self.assertEqual(h.session.calls, [])

    def test_bootstrap_mandatory_import_install_and_failure_propagation(self):
        source = (LIBRARY / "bootstrap.py").read_text()
        tree = ast.parse(source)
        self.assertFalse(any(isinstance(node, ast.Try) for node in ast.walk(tree)))
        for failing in (False, True, "missing"):
            with self.subTest(failing=failing):
                events = []

                def install():
                    events.append("install")
                    if failing:
                        raise RuntimeError("incompatible contract")

                modules = {"zlib_fast": module("zlib_fast", enable=lambda: events.append("zlib")),
                           "runtime": None if failing == "missing" else module("runtime", install=install)}
                with patch.dict("sys.modules", modules), patch("runpy.run_module", side_effect=lambda *a, **k: events.append((a, k))):
                    if failing:
                        with self.assertRaises((RuntimeError, ModuleNotFoundError)):
                            exec(compile(source, str(LIBRARY / "bootstrap.py"), "exec"), {})
                        self.assertEqual(events, ["zlib"] if failing == "missing" else ["zlib", "install"])
                    else:
                        exec(compile(source, str(LIBRARY / "bootstrap.py"), "exec"), {})
                        self.assertEqual(events, ["zlib", "install", (("supervisor",), {"run_name": "__main__"})])

    def test_readonly_mounts_recreation_shared_lock_and_packaging(self):
        launcher = OVERLAY / "usr/sbin/haos-supervisor"
        source = launcher.read_text()
        self.assertIn('SUPERVISOR_IMAGE="ghcr.io/home-assistant/${SUPERVISOR_ARCH}-hassio-supervisor"', source)
        for mount in ("--mount type=bind,src=/usr/lib/haos-rock5b-update,dst=/rock5b,readonly",
                      "--mount type=bind,src=/usr/lib/haos-rock5b-update/supervisor-run,dst=/etc/services.d/supervisor/run,readonly",
                      "-v /run/supervisor:/run/os:rw", "-e SUPERVISOR_MACHINE=${SUPERVISOR_MACHINE}"):
            self.assertIn(mount, source)
        rebuild = source[source.index("    OTA_MOUNT="):source.index("# If Supervisor container is missing")]
        for text in (".RW", "/usr/lib/haos-rock5b-update:false", "/usr/lib/haos-rock5b-update/supervisor-run:false",
                     "docker container rm --force hassio_supervisor", 'SUPERVISOR_CONTAINER_ID=""'):
            self.assertIn(text, rebuild)
        for path in (launcher, LIBRARY / "supervisor-run", OVERLAY / "usr/sbin/haos-rock5b-update"):
            self.assertTrue(path.stat().st_mode & stat.S_IXUSR, str(path))
        run_source = (LIBRARY / "supervisor-run").read_text()
        self.assertIn('PYTHONMALLOC="${PYTHONMALLOC:-mimalloc}"', run_source)
        self.assertIn("exec python3 /rock5b/bootstrap.py", run_source)
        service = OVERLAY / "usr/lib/systemd/system/haos-rock5b-ota.service"
        link = service.parent / "multi-user.target.wants/haos-rock5b-ota.service"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), service)
        self.assertIn("ExecStart=/usr/bin/python3 /usr/lib/haos-rock5b-update/server.py", service.read_text())
        config = (ROOT / "buildroot-external/configs/rock5b_defconfig").read_text()
        self.assertIn("BR2_PACKAGE_PYTHON3=y", config)
        self.assertIn('BR2_PACKAGE_HASSIO_MACHINE="qemuarm-64"', config)
        workflow = (ROOT / ".github/workflows/rock5b-image-build.yml").read_text()
        config_audit = workflow.split("- name: Audit the resolved Buildroot config", 1)[1].split("- name:", 1)[0]
        self.assertIn("BR2_PACKAGE_PYTHON3; do", config_audit)
        artifacts = workflow.split("- name: Assert stage artifacts", 1)[1].split("- name:", 1)[0]
        for path in ("sbin/haos-supervisor", "lib/haos-rock5b-update/bootstrap.py",
                     "lib/haos-rock5b-update/runtime.py", "lib/haos-rock5b-update/server.py",
                     "lib/haos-rock5b-update/supervisor-run", "lib/systemd/system/haos-rock5b-ota.service"):
            self.assertIn(path, artifacts)
        self.assertIn('test -x "/mnt/output/target/usr/${f}"', artifacts)
        self.assertIn("bin/python3", artifacts)
        self.assertIn('cmp -s "buildroot-external/board/radxa/rock5b/rootfs-overlay/usr/${f}"', artifacts)
        self.assertIn("multi-user.target.wants/haos-rock5b-ota.service)", artifacts)
        self.assertIn("= ../haos-rock5b-ota.service", artifacts)
        with Harness() as h:
            self.assertEqual(h.production_lock, "/run/os/rock5b-update.lock")
            self.assertEqual(h.runtime.SOCKET, "/run/os/rock5b-ota.sock")
            self.assertEqual(h.runtime.BASE_URL, "http://rock5b-ota")
        self.assertIn("lock=/run/supervisor/rock5b-update.lock", (OVERLAY / "usr/sbin/haos-rock5b-update").read_text())


class SupervisorOtaFlowTests(unittest.IsolatedAsyncioTestCase):
    def assert_clean(self, h, *, original_job=True):
        self.assertEqual(list(h.base.glob("*.raucb")), [])
        self.assertEqual(h.events.count("cleanup"), int(original_job))
        self.assertTrue(all(output.closed for output in h.outputs))
        h.assert_lock_free()
        self.assertEqual(h.reboots, 0)
        self.assertEqual(h.session.local_depth, 0)
        self.assertEqual(h.session.local_closed, len(h.local_transports))

    def assert_non_os_official(self, h):
        for name in ("supervisor", "cli", "dns", "audio", "observer", "multicast"):
            self.assertEqual(str(getattr(h.updater, "version_" + name)), "2026.12.1")
            self.assertEqual(getattr(h.updater, "image_" + name), f"ghcr.io/home-assistant/aarch64-{name}")
        self.assertEqual(str(h.updater.version_homeassistant), "2026.12.2")
        self.assertEqual(h.updater.image_homeassistant, "ghcr.io/home-assistant/qemuarm-64-homeassistant")
        self.assertEqual(h.updater.channel, "stable")

    async def test_implicit_and_explicit_manager_and_real_api_flow(self):
        # Direct manager and fixed REST handler tests do not drive HA UI or CLI.
        for entry in ("manager-latest", "manager-version", "api-latest", "api-version",
                      "manager-cached-version", "api-cached-version"):
            with self.subTest(entry=entry), Harness() as h:
                if "-cached-" in entry:
                    self.assertEqual(h.updater._data["ota"], "https://stale-official.invalid/{version}.raucb")
                    self.assertEqual(str(h.manager.latest_version), CURRENT)
                    self.assertFalse(h.manager.need_update)
                else:
                    await h.updater.reload()
                    self.assert_non_os_official(h)
                    self.assertEqual([url for url, _ in h.session.calls],
                                     [BASE_URL + "/version", OFFICIAL_INDEX.format(channel="stable")])
                    self.assertEqual(str(h.manager.latest_version), TARGET)
                    self.assertTrue(h.manager.need_update)
                h.events.clear()
                if entry.startswith("api"):
                    value = {"version": TARGET} if entry.endswith("version") else {}
                    await h.api.update(Response(value=value))
                else:
                    await h.manager.update(NumericVersion(TARGET) if entry.endswith("version") else None)
                self.assertEqual(h.events, ["job-enter:os_manager_update", "url", "download",
                    "get:" + BASE_URL + f"/ota/{TARGET}/haos_rock5b-{TARGET}.raucb", "get:" + BASE_URL + "/ready",
                    "validated", "signal-open", "install", "signal-wait", "signal-close", "cleanup", "issue",
                    "job-exit:os_manager_update"])
                self.assertEqual(len(h.rauc.installs), 1)
                self.assertEqual(str(h.manager.version_pending), TARGET)
                self.assertEqual(h.issues, [(("REBOOT_REQUIRED", "SYSTEM"), {"suggestions": ["EXECUTE_REBOOT"]})])
                info = await h.api.info(Response(value={}))
                self.assertEqual(str(info["version"]), CURRENT)
                self.assertEqual(str(info["version_pending"]), TARGET)
                self.assertFalse(info["update_available"])
                h.homeassistant.version = None
                self.assertEqual(str((await h.api.info(Response(value={})))["version"]), TARGET)
                self.assert_clean(h)

    async def test_os_requests_use_only_private_unix_session_not_bridge_or_proxy(self):
        with Harness() as h:
            untrusted = NS(get=lambda *a, **k: self.fail("OS reached the network websession"))
            h.manager.sys_websession = untrusted
            await h.updater.reload()
            self.assert_non_os_official(h)
            await h.manager.update(NumericVersion(TARGET))
            self.assertEqual(h.local_transports, ["/run/os/rock5b-ota.sock"] * 2)
            self.assertEqual(len(h.rauc.installs), 1)
            self.assert_clean(h)

    async def test_missing_unix_transport_never_uses_network_fallback(self):
        with Harness() as h:
            with patch.object(h.runtime.aiohttp, "UnixConnector", side_effect=ClientError("missing socket")):
                await h.updater.reload()
                self.assert_non_os_official(h)
                self.assertEqual(str(h.manager.latest_version), CURRENT)
                with self.assertRaises(HassOSUpdateError):
                    await h.manager.update(NumericVersion(TARGET))
            self.assertEqual([url for url, _ in h.session.calls], [OFFICIAL_INDEX.format(channel="stable")])
            self.assertEqual(h.rauc.installs, [])
            self.assert_clean(h)

    async def test_cache_cannot_supply_os_latest_map_or_ota_before_reload(self):
        with Harness(install=False) as baseline:
            self.assertEqual(str(baseline.updater.version_hassos), "18.99")
        with Harness() as h:
            self.assertEqual(str(h.updater._data["hassos_unrestricted"]), "19.0")
            self.assertEqual(str(h.manager.latest_version), CURRENT)
            self.assertEqual(str(h.manager.latest_version_unrestricted), CURRENT)
            self.assertEqual(h.updater.upgrade_map_hassos, {})
            self.assertEqual(h.updater.ota_url, BASE_URL + "/ota/{version}/{os_name}_{board}-{version}.raucb")
            info = await h.api.info(Response(value={}))
            self.assertFalse(info["update_available"])
            await h.updater.load()  # Execute original load: known current needs no force refresh.
            self.assertEqual(h.session.calls, [])
            with self.assertRaises(HassOSUpdateError):
                await h.manager.update()
            self.assertEqual(h.rauc.installs, [])
            self.assert_clean(h, original_job=False)

    async def test_local_discovery_failure_only_clears_os_and_official_fetch_still_runs(self):
        cases = [Response(503), ClientError("down"), TimeoutError(),
                 Response(value={}, error=ValueError("invalid local index")), Response(value={}),
                 Response(value={"version": None}), Response(value={"version": "unknown"}),
                 Response(value={"version": CURRENT}), Response(value={"version": "18.4.0.1"}),
                 Response(value={"version": "19.0.0.1"}), Response(value={"version": "18.5.0.0"}),
                 Response(value={"version": "18.65536.0.1"})]
        for response in cases:
            with self.subTest(response=getattr(response, "value", response)), Harness() as h:
                h.updater._rock5b_latest = NumericVersion(TARGET)
                h.session.version = response
                h.supervisor.need_update = True
                await h.updater.reload()
                self.assertIsNone(h.updater._rock5b_latest)
                self.assertEqual(str(h.manager.latest_version), CURRENT)
                self.assertFalse(h.manager.need_update)
                self.assertEqual(h.updater._data["hassos_upgrade"], {})
                self.assertEqual(h.updater._data["ota"], h.updater.ota_url)
                self.assert_non_os_official(h)
                self.assertEqual(h.auto_updates, 1)
                self.assertIn("job-exit:updater_fetch_data", h.events)
                self.assertEqual([url for url, _ in h.session.calls],
                                 [BASE_URL + "/version", OFFICIAL_INDEX.format(channel="stable")])
                self.assertEqual(h.saved[-1]["hassos_unrestricted"], CURRENT)
                self.assertEqual(h.notifications[-1], "os")
                with self.assertRaises(HassOSUpdateError):
                    await h.manager.update()
                self.assertEqual(h.rauc.installs, [])

    async def test_original_load_connectivity_listener_and_official_failure_paths(self):
        with Harness() as h:
            h.manager._version = None
            await h.updater.load()  # Original load really calls the wrapped reload.
            self.assertEqual(len(h.session.calls), 2)
            self.assert_non_os_official(h)
            self.assertIsNone(h.manager.latest_version)
        with Harness() as h:
            h.supervisor.connectivity = False
            await h.updater.reload()
            await h.updater.reload()
            self.assertEqual(len(h.listeners), 1)
            self.assertEqual(h.listeners[0].event, "SUPERVISOR_CONNECTIVITY_CHANGE")
            self.assertFalse(any(url.startswith("https:") for url, _ in h.session.calls))
            h.supervisor.connectivity = True
            await h.listeners[0].callback(True)
            self.assertEqual(h.removed, [h.listeners[0]])
            self.assertIsNone(h.updater._connectivity_listener)
            self.assert_non_os_official(h)
        for index in (Response(503), ClientError("official offline"), Response(body=b"not-json"),
                      Response(value={"channel": "beta"})):
            with self.subTest(index=index), Harness() as h:
                h.updater._data["homeassistant"] = NumericVersion("2026.11.0")
                h.session.index = index
                await h.updater.reload()  # Original reload suppresses UpdaterError, awaits detached job.
                self.assertEqual(str(h.updater.version_homeassistant), "2026.11.0")
                self.assertEqual(str(h.manager.latest_version), TARGET)
                self.assertEqual(h.updater.upgrade_map_hassos, {})
                self.assertEqual(h.saved[-1]["hassos_unrestricted"], TARGET)

    async def test_strict_versions_board_and_any_pending_rejected_before_original_job(self):
        versions = ["unknown", "18.5", "18.5.dev1", "18.5.0.0", "018.5.0.2", "18.05.0.2",
                    "18.5.00.2", "18.5.0.02", "18.65536.0.2", "18.5.0.65536", "18.5.0.2\n",
                    "18%2e5.0.2", CURRENT, "18.4.0.1", "19.0.0.1", "18.5.0.2/../x"]
        cases = [(version, "rock5b", CURRENT, None) for version in versions]
        cases += [(TARGET, "green", CURRENT, None), (TARGET, None, CURRENT, None),
                  (TARGET, "rock5b", None, None), (TARGET, "rock5b", "unknown", None)]
        cases += [(TARGET, "rock5b", CURRENT, pending) for pending in (TARGET, CURRENT, "18.6.0.1", "17.0.0.1")]
        for version, board, current, pending in cases:
            with self.subTest(version=version, board=board, current=current, pending=pending), Harness() as h:
                h.manager._board = board
                h.manager._version = NumericVersion(current) if current is not None else None
                h.manager._version_pending = NumericVersion(pending) if pending is not None else None
                with self.assertRaises(HassOSUpdateError):
                    await h.manager.update(version)
                self.assertEqual(h.session.calls, [])
                self.assertEqual(h.rauc.installs, [])
                self.assertEqual(h.events, [])
                self.assert_clean(h, original_job=False)

    async def test_download_rejects_redirects_headers_size_hash_and_no_ready_with_original_cleanup(self):
        normal = {"Content-Length": str(len(BUNDLE)), "X-Rock5b-SHA256": hashlib.sha256(BUNDLE).hexdigest()}
        cases = [("redirect", Response(302)), ("non200", Response(500)),
                 ("missing-size", Response(body=BUNDLE, headers={"X-Rock5b-SHA256": normal["X-Rock5b-SHA256"]})),
                 ("missing-hash", Response(body=BUNDLE, headers={"Content-Length": str(len(BUNDLE))})),
                 ("bad-hash", Response(body=BUNDLE, headers={**normal, "X-Rock5b-SHA256": "0" * 64})),
                 ("short", Response(body=BUNDLE[:-1], headers=normal)),
                 ("oversized", Response(body=BUNDLE + b"x", headers=normal)),
                 ("malformed-size", Response(body=BUNDLE, headers={**normal, "Content-Length": "2.5"})),
                 ("zero-size", Response(body=BUNDLE, headers={**normal, "Content-Length": "0"})),
                 ("overflow-size", Response(body=BUNDLE, headers={**normal, "Content-Length": "4294967297"})),
                 ("malformed-hash", Response(body=BUNDLE, headers={**normal, "X-Rock5b-SHA256": "xyz"})),
                 ("down", ClientError("service down")), ("timeout", TimeoutError()),
                 ("no-ready", Response(503)), ("ready-down", ClientError("ready down"))]
        for name, response in cases:
            with self.subTest(case=name), Harness() as h:
                if name in ("no-ready", "ready-down"):
                    h.session.ready = response
                else:
                    h.session.bundle = response
                with self.assertRaises(HassOSUpdateError):
                    await h.manager.update(NumericVersion(TARGET))
                self.assertEqual(h.rauc.installs, [])
                self.assertEqual(h.issues, [])
                self.assertIsNone(h.manager.version_pending)
                self.assertNotIn("signal-open", h.events)
                self.assertEqual(any(url.endswith("/ready") for url, _ in h.session.calls),
                                 name in ("no-ready", "ready-down"))
                if isinstance(response, Response):
                    self.assertTrue(response.exited)
                self.assert_clean(h)

    async def test_untrusted_or_encoded_download_path_fails_inside_original_finally(self):
        good = BASE_URL + f"/ota/{TARGET}/haos_rock5b-{TARGET}.raucb"
        urls = ["https://official.invalid/ota.raucb", good.replace("rock5b-ota", "172.30.32.2"),
                good.replace("18.5", "18%2e5"), good + "?redirect=1", good + "/../x",
                good.replace("haos_rock5b", "haos_green"), good.replace("/ota/", "/ota//")]
        for url in urls:
            with self.subTest(url=url), Harness() as h:
                # Keep original update body and finally, inject only its URL input.
                h.manager._get_download_url = lambda version: url
                with self.assertRaises(HassOSUpdateError):
                    await h.manager.update(NumericVersion(TARGET))
                self.assertEqual(h.session.calls, [])
                self.assertEqual(h.rauc.installs, [])
                self.assert_clean(h)

    async def test_full_job_shared_flock_install_success_failure_cancel_and_independent_tool(self):
        for outcome in ("success", "dbus-failure", "signal-failure", "cancel"):
            with self.subTest(outcome=outcome), Harness() as h:
                h.rauc.pause = True
                if outcome == "dbus-failure":
                    h.rauc.error = DBusError("synthetic bus failure")
                if outcome == "signal-failure":
                    h.rauc.completed = (1,)
                task = asyncio.create_task(h.manager.update(NumericVersion(TARGET)))
                try:
                    await asyncio.wait_for(h.rauc.started.wait(), timeout=2)
                    h.assert_lock_held()
                    for command in ("check", "install"):
                        result = h.independent_tool(command)
                        self.assertNotEqual(result.returncode, 0, result.stdout)
                        self.assertIn("Another Rock 5B update operation is running", result.stderr)
                    with self.assertRaisesRegex(HassOSUpdateError, "Another Rock 5B"):
                        await h.manager.update(NumericVersion(TARGET))
                    if outcome == "cancel":
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                    else:
                        h.rauc.gate.set()
                        if outcome == "success":
                            await task
                        else:
                            with self.assertRaises(HassOSUpdateError):
                                await task
                    self.assert_clean(h)
                    self.assertEqual(str(h.manager.version_pending) if h.manager.version_pending else None,
                                     TARGET if outcome == "success" else None)
                    if outcome == "signal-failure":
                        self.assertLess(h.events.index("cleanup"), h.events.index("rauc-refresh"))
                        self.assertLess(h.events.index("rauc-refresh"), h.events.index("job-exit:os_manager_update"))
                finally:
                    if not task.done():
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task

    async def test_lock_kept_after_install_until_signal_and_original_job_finish(self):
        with Harness() as h:
            h.rauc.pause_wait = True
            task = asyncio.create_task(h.manager.update(NumericVersion(TARGET)))
            try:
                await asyncio.wait_for(h.rauc.wait_started.wait(), 2)
                h.assert_lock_held()
                self.assertTrue((h.base / f"hassos-{TARGET}.raucb").exists())
                h.rauc.wait_gate.set()
                await task
                self.assert_clean(h)
            finally:
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    async def test_cancellation_during_executor_lock_acquisition_does_not_leak_flock(self):
        for acquired_first in (False, True):
            with self.subTest(acquired_first=acquired_first), Harness() as h:
                started, resume = asyncio.Event(), asyncio.Event()

                async def gated_executor(function, *args):
                    if function is h.runtime.acquire_lock:
                        handle = function() if acquired_first else None
                        started.set()
                        await resume.wait()
                        return handle if acquired_first else function()
                    return await h.executor(function, *args)

                h.manager.sys_run_in_executor = gated_executor
                task = asyncio.create_task(h.manager.update(NumericVersion(TARGET)))
                try:
                    await asyncio.wait_for(started.wait(), 2)
                    if acquired_first:
                        h.assert_lock_held()
                    task.cancel()
                    resume.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.assertEqual(h.rauc.installs, [])
                    self.assert_clean(h, original_job=False)
                finally:
                    resume.set()
                    if not task.done():
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task

    async def test_external_flock_and_original_job_conditions_fail_closed_and_release(self):
        with Harness() as h, h.lock.open("a") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(HassOSUpdateError, "Another Rock 5B"):
                await h.manager.update(NumericVersion(TARGET))
            self.assertEqual(h.events, [])
            self.assertEqual(h.rauc.installs, [])
            fcntl.flock(owner, fcntl.LOCK_UN)
            h.assert_lock_free()
        for condition in (JobCondition.HAOS, JobCondition.HEALTHY, JobCondition.INTERNET_SYSTEM,
                          JobCondition.RUNNING, JobCondition.SUPERVISOR_UPDATED):
            with self.subTest(condition=condition), Harness() as h:
                h.manager.blocked_conditions.add(condition)
                with self.assertRaises(HassOSJobError):
                    await h.manager.update(NumericVersion(TARGET))
                self.assertEqual(h.session.calls, [])
                self.assertEqual(h.rauc.installs, [])
                self.assert_clean(h, original_job=False)


if __name__ == "__main__":
    unittest.main()
