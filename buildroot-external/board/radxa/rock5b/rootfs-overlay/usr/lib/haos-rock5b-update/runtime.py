import ast
import asyncio
import fcntl
import functools
import hashlib
import inspect
import json
import logging
import re
import textwrap

import aiohttp
from awesomeversion import AwesomeVersion

BASE_URL = "http://rock5b-ota"
SOCKET = "/run/os/rock5b-ota.sock"
LOCK = "/run/os/rock5b-update.lock"
LOGGER = logging.getLogger("rock5b.ota")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.([1-9][0-9]*)\Z")


def stable_version(value):
    match = VERSION.fullmatch(str(value))
    if not match or any(int(part) > 65535 for part in match.groups()):
        raise ValueError("Only four-section Rock 5B stable versions are supported")
    return str(value)


def installation_contract(function):
    def structural(value):
        if isinstance(value, ast.AST):
            return {"node": type(value).__name__, **{
                name: structural(field) for name, field in ast.iter_fields(value)
                if field is not None and field != []
            }}
        if isinstance(value, list):
            return [structural(item) for item in value]
        return value

    payload = json.dumps(structural(function.body), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def acquire_lock():
    handle = open(LOCK, "a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        handle.close()
        raise
    return handle


def install():
    from supervisor.const import ATTR_HASSOS_UNRESTRICTED, ATTR_HASSOS_UPGRADE, ATTR_OTA
    from supervisor.exceptions import HassOSUpdateError
    from supervisor.os.manager import OSManager
    from supervisor.updater import Updater

    for cls, name, parameters in (
        (Updater, "reload", ("self",)),
        (OSManager, "update", ("self", "version")),
        (OSManager, "_get_download_url", ("self", "version")),
    ):
        if tuple(inspect.signature(getattr(cls, name)).parameters) != parameters:
            raise RuntimeError(f"Unsupported Supervisor OS update contract: {name}")
    if tuple(inspect.signature(OSManager._download_raucb).parameters) not in {
        ("self", "url", "raucb"), ("self", "url", "raucb", "version")
    }:
        raise RuntimeError("Unsupported Supervisor OS update contract: _download_raucb")
    for name in ("version_hassos", "version_hassos_unrestricted", "upgrade_map_hassos", "ota_url"):
        if not isinstance(getattr(Updater, name), property):
            raise RuntimeError(f"Unsupported Supervisor updater contract: {name}")
    if getattr(OSManager, "_rock5b_runtime", False):
        raise RuntimeError("Rock 5B runtime already installed")

    original_reload = Updater.reload
    original_update = OSManager.update
    source = textwrap.dedent(inspect.getsource(inspect.unwrap(original_update)))
    function = ast.parse(source).body[0]
    if installation_contract(function) not in {
        "31f01a313bd80a2ec9faee6f4717f98355e723599cf0f1f12fd05fc886142b6e",
        "56c2492dbea32acf3ac6e5054f99f4508a1f3b81bbc936cf87c4f7fe47c94ae0",
    }:
        raise RuntimeError("Unreviewed Supervisor OS installation contract; refusing unguarded startup")

    def latest(updater):
        return getattr(updater, "_rock5b_latest", None) or updater.sys_os.version

    def publish(updater):
        updater._data[ATTR_HASSOS_UNRESTRICTED] = latest(updater)
        updater._data[ATTR_HASSOS_UPGRADE] = {}
        updater._data[ATTR_OTA] = BASE_URL + "/ota/{version}/{os_name}_{board}-{version}.raucb"

    @functools.wraps(original_reload)
    async def reload(updater):
        updater._rock5b_latest = None
        try:
            async with aiohttp.ClientSession(
                connector=aiohttp.UnixConnector(path=SOCKET), trust_env=False
            ) as session:
                async with session.get(
                    BASE_URL + "/version", timeout=aiohttp.ClientTimeout(total=22), allow_redirects=False
                ) as response:
                    if response.status != 200:
                        raise ValueError("Rock 5B version service unavailable")
                    data = await response.json()
                    candidate = data["version"]
                    if candidate is not None:
                        candidate = AwesomeVersion(stable_version(candidate))
                        current = updater.sys_os.version
                        if current is None or candidate.major != current.major or candidate <= current:
                            raise ValueError("Unsupported Rock 5B upgrade path")
                        updater._rock5b_latest = candidate
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError, KeyError, TypeError):
            LOGGER.warning("Rock 5B OS discovery unavailable; official non-OS updates remain enabled")
        publish(updater)
        try:
            await original_reload(updater)
        finally:
            publish(updater)
            await updater.save_data()
            updater.sys_homeassistant.websocket.supervisor_update_event("os")

    def download_url(manager, version):
        if manager.board != "rock5b":
            raise HassOSUpdateError("Rock 5B OS update board mismatch", LOGGER.error)
        try:
            value = stable_version(version)
            current = manager.version
            target = AwesomeVersion(value)
            if current is None or target.major != current.major or target <= current:
                raise ValueError("Unsupported Rock 5B upgrade path")
        except ValueError as error:
            raise HassOSUpdateError(str(error), LOGGER.error) from error
        return BASE_URL + f"/ota/{value}/haos_rock5b-{value}.raucb"

    async def download(manager, url, raucb, version=None):
        prefix = BASE_URL + "/ota/"
        try:
            if not url.startswith(prefix):
                raise ValueError("Untrusted Rock 5B OS download source")
            value = stable_version(url[len(prefix):].split("/", 1)[0])
            if version is not None and str(version) != value:
                raise ValueError("Rock 5B OS download version mismatch")
            if url != download_url(manager, AwesomeVersion(value)):
                raise ValueError("Invalid Rock 5B OS download path")
            digest = hashlib.sha256()
            received = 0
            timeout = aiohttp.ClientTimeout(total=3600, connect=180)
            async with aiohttp.ClientSession(
                connector=aiohttp.UnixConnector(path=SOCKET), trust_env=False
            ) as session:
                async with session.get(url, timeout=timeout, allow_redirects=False) as response:
                    if response.status != 200:
                        raise ValueError("Rock 5B bundle validation service refused update")
                    size = int(response.headers["Content-Length"])
                    checksum = response.headers["X-Rock5b-SHA256"]
                    if not 0 < size <= 4294967296 or not re.fullmatch(r"[0-9a-f]{64}", checksum):
                        raise ValueError("Invalid verified Rock 5B bundle metadata")
                    output = await manager.sys_run_in_executor(raucb.open, "wb")
                    try:
                        while chunk := await response.content.read(1048576):
                            received += len(chunk)
                            if received > size:
                                raise ValueError("Rock 5B bundle exceeds verified size")
                            digest.update(chunk)
                            await manager.sys_run_in_executor(output.write, chunk)
                    finally:
                        await manager.sys_run_in_executor(output.close)
                if received != size or digest.hexdigest() != checksum:
                    raise ValueError("Rock 5B bundle differs from verified content")
                async with session.get(
                    BASE_URL + "/ready", timeout=aiohttp.ClientTimeout(total=20), allow_redirects=False
                ) as response:
                    if response.status != 200:
                        raise ValueError("Rock 5B boot slot is not ready for installation")
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError, KeyError) as error:
            raise HassOSUpdateError(f"Rock 5B OS update refused: {error}", LOGGER.error) from error

    @functools.wraps(original_update)
    async def update(manager, version=None):
        if manager.version_pending is not None:
            raise HassOSUpdateError("An OS update already awaits reboot", LOGGER.error)
        download_url(manager, version or manager.latest_version)
        acquisition = asyncio.ensure_future(manager.sys_run_in_executor(acquire_lock))
        try:
            handle = await asyncio.shield(acquisition)
        except asyncio.CancelledError:
            try:
                handle = await acquisition
            except OSError:
                pass
            else:
                await manager.sys_run_in_executor(handle.close)
            raise
        except OSError as error:
            raise HassOSUpdateError("Another Rock 5B update operation is running", LOGGER.error) from error
        try:
            await original_update(manager, version)
        finally:
            await manager.sys_run_in_executor(handle.close)

    Updater.version_hassos = property(latest)
    Updater.version_hassos_unrestricted = property(latest)
    Updater.upgrade_map_hassos = property(lambda updater: {})
    Updater.ota_url = property(lambda updater: BASE_URL + "/ota/{version}/{os_name}_{board}-{version}.raucb")
    Updater.reload = reload
    OSManager._get_download_url = download_url
    OSManager._download_raucb = download
    OSManager.update = update
    OSManager._rock5b_runtime = True
    LOGGER.warning("Rock 5B OS update guard installed; official non-OS update routes unchanged")
