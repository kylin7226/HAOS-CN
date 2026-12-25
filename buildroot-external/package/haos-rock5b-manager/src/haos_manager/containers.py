"""Narrow Docker Unix-engine operations, fail-closed adoption and transactions.

The internal public-CLI/Docker inventory producer supplies managed-inventory.json:
{complete:true, boot_id:..., generated_at:<epoch>, expires_at:<epoch>, ids:[...]}
The inventory must cover Core, Supervisor, plugins and all apps. Without a
fresh inventory, EVERYTHING is unknown/readonly, including adopted records.
No label is ever evidence that a container is independent.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime
import hashlib
import math
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
from urllib.parse import quote

from .host import Rejected, Store, fields, integer, readonly, text


ID_PATTERN = r"[a-f0-9]{64}"
IMAGE_PATTERN = r"[a-z0-9][a-z0-9./_-]{0,180}@sha256:[a-f0-9]{64}"
FIXTURE_ID = "a" * 64
MANAGED_ID = "b" * 64
FIXTURE_IMAGE = "example.invalid/rock5b/demo@sha256:" + "1" * 64
FIXTURE_NEW_IMAGE = "example.invalid/rock5b/demo@sha256:" + "2" * 64


async def _gather(*awaitables):
    """Cancel and reap sibling requests on failure as well as caller cancellation."""
    tasks = [asyncio.create_task(value) for value in awaitables]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


class Engine:
    """Fixed local socket, fixed routes; not a general HTTP/Docker proxy."""
    SOCKET = Path("/run/docker.sock")
    LIMIT = 4 * 1024 * 1024

    async def _request(self, method: str, route: str, payload=None):
        info = self.SOCKET.stat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0:
            raise Rejected("untrusted Docker socket")
        body = b"" if payload is None else json.dumps(payload).encode()
        if len(body) > self.LIMIT:
            raise Rejected("Docker request too large")
        writer = None
        try:
            async with asyncio.timeout(20):
                reader, writer = await asyncio.open_unix_connection(str(self.SOCKET), limit=65536)
                writer.write((f"{method} {route} HTTP/1.1\r\nHost: localhost\r\n"
                              "Connection: close\r\nContent-Type: application/json\r\n"
                              f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
                await writer.drain()
                header = await reader.readuntil(b"\r\n\r\n")
                rows = header.decode("ascii").split("\r\n")
                status_parts = rows[0].split() if rows else []
                if len(status_parts) < 2 or not status_parts[0].startswith("HTTP/") or not status_parts[1].isdigit():
                    raise Rejected("invalid Docker status line")
                status = int(status_parts[1])
                headers = {}
                for row in rows[1:]:
                    if row:
                        key, value = row.split(":", 1)
                        key = key.lower()
                        if key in headers:
                            raise Rejected("ambiguous Docker response")
                        headers[key] = value.strip()
                if "content-length" in headers and "transfer-encoding" in headers:
                    raise Rejected("ambiguous Docker framing")
                if headers.get("transfer-encoding") == "chunked":
                    chunks, count = [], 0
                    while True:
                        size = int((await reader.readline()).strip(), 16)
                        if size < 0 or count + size > self.LIMIT:
                            raise Rejected("Docker response too large")
                        if not size:
                            # No extension/trailer fields are accepted by this narrow client.
                            if await reader.readexactly(2) != b"\r\n":
                                raise Rejected("unsupported Docker trailers")
                            break
                        chunks.append(await reader.readexactly(size))
                        count += size
                        if await reader.readexactly(2) != b"\r\n":
                            raise Rejected("invalid Docker chunk")
                    result = b"".join(chunks)
                elif "content-length" in headers:
                    length = integer(int(headers["content-length"]), 0, self.LIMIT)
                    result = await reader.readexactly(length)
                elif status in (204, 304):
                    result = b""
                else:
                    raise Rejected("unsupported Docker response framing")
                if status not in (200, 201, 204, 304):
                    raise Rejected("Docker operation failed")
                return json.loads(result) if result else None
        except (OSError, ValueError, IndexError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError) as exc:
            raise Rejected("Docker unavailable or invalid bounded response") from exc
        finally:
            if writer is not None:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), 0.5)
                except (OSError, TimeoutError):
                    pass

    async def stats(self, identity: str):
        identity = text(identity, ID_PATTERN, 64)
        # No streaming connections or browser-provided Engine query parameters.
        return await self._request("GET", f"/containers/{identity}/stats?stream=false&one-shot=true")

    async def list(self):
        return await self._request("GET", "/containers/json?all=true")

    def approved_images(self):
        approved = self.store.read("images.json", {}).get("arm64", [])
        if type(approved) is not list:
            raise Rejected("approved image policy unavailable")
        images = []
        for reference in approved[:64]:
            if isinstance(reference, str) and re.fullmatch(IMAGE_PATTERN, reference):
                images.append({"reference": reference})
        return {"ok": True, "images": images,
                "reason": "local ARM64 digest allowlist; mutable tags and implicit pulls are prohibited"}

    async def inspect(self, identity: str):
        identity = text(identity, ID_PATTERN, 64)
        return await self._request("GET", f"/containers/{identity}/json?size=true")

    async def image(self, reference: str):
        reference = text(reference, IMAGE_PATTERN, 256)
        return await self._request("GET", f"/images/{quote(reference, safe='')}/json")

    async def create(self, name: str, config: dict):
        name = text(name, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", 101)
        return await self._request("POST", f"/containers/create?name={name}", config)

    async def rename(self, identity: str, name: str):
        text(identity, ID_PATTERN, 64)
        text(name, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", 101)
        return await self._request("POST", f"/containers/{identity}/rename?name={name}")

    async def action(self, identity: str, action: str):
        text(identity, ID_PATTERN, 64)
        if action not in {"start", "stop", "restart"}:
            raise Rejected("unsupported container action")
        suffix = "?t=10" if action in {"stop", "restart"} else ""
        return await self._request("POST", f"/containers/{identity}/{action}{suffix}")

    async def remove(self, identity: str):
        text(identity, ID_PATTERN, 64)
        # Docker atomically refuses deletion of an active container. Never force,
        # remove volumes, prune images, or touch active log files.
        return await self._request("DELETE", f"/containers/{identity}?force=false&v=false")

    async def image_list(self):
        return await self._request("GET", "/images/json")

    async def df(self):
        return await self._request("GET", "/system/df")

    async def info(self):
        return await self._request("GET", "/info")

    async def image_remove(self, identity: str):
        text(identity, r"sha256:[a-f0-9]{64}", 71)
        # force=false: Docker itself refuses images referenced by any container.
        return await self._request("DELETE", f"/images/{identity}?force=false")

    async def build_prune(self):
        # Build cache only; BuildKit never prunes records that an active build uses.
        return await self._request("POST", "/build/prune?all=true")


def _bytes(value, default=0):
    if value is None:
        return default
    if type(value) is not int or value < 0 or value > 2**62:
        raise Rejected("engine byte accounting malformed")
    return value


def _usage(usage) -> dict:
    """`docker system df` readback; only build-cache records not in active use count."""
    if type(usage) is not dict:
        raise Rejected("engine usage readback malformed")
    cache = usage.get("BuildCache")
    if cache is None:
        cache = []
    if type(cache) is not list or len(cache) > 512:
        raise Rejected("engine build cache inventory malformed")
    idle = [entry for entry in cache if isinstance(entry, dict) and entry.get("InUse") is not True]
    build = sum(_bytes(entry.get("Size")) for entry in idle)
    return {"layers_bytes": _bytes(usage.get("LayersSize")), "build_cache_bytes": build,
            "build_cache_entries": len(idle)}


class FixtureEngine:
    """Deterministic isolated engine; faults/hooks are exclusively test controls."""
    def __init__(self):
        self.calls = []
        self.fail_next: dict[str, int] = {}
        self.counter = 0
        self.before_remove = None
        self.images = {FIXTURE_IMAGE: {"Id": "sha256:" + "1" * 64, "Architecture": "arm64", "Os": "linux", "RepoDigests": [FIXTURE_IMAGE]},
                       FIXTURE_NEW_IMAGE: {"Id": "sha256:" + "2" * 64, "Architecture": "arm64", "Os": "linux", "RepoDigests": [FIXTURE_NEW_IMAGE]}}
        self.containers = {FIXTURE_ID: self._container(FIXTURE_ID, "demo", FIXTURE_IMAGE),
                           MANAGED_ID: self._container(MANAGED_ID, "homeassistant", FIXTURE_IMAGE)}
        self.containers[MANAGED_ID]["Config"]["Labels"] = {"io.hass.type": "homeassistant"}
        self.mirrors = ["https://mirror.example.invalid/"]
        self.removed_images = set()
        self.dangling_image = "sha256:" + "3" * 64
        self.build_cache = [{"ID": "fixture-cache-1", "Type": "regular", "Description": "fixture layer",
                             "InUse": False, "Shared": False, "Size": 4096},
                            {"ID": "fixture-cache-2", "Type": "regular", "Description": "fixture layer",
                             "InUse": True, "Shared": False, "Size": 2048}]

    @staticmethod
    def _container(identity, name, image):
        return {"Id": identity, "Name": "/" + name, "Created": "2026-01-01T00:00:00Z",
                "Image": "sha256:" + image.split(":")[-1],
                "Config": {"Image": image, "User": "1000:1000", "Env": ["DEMO=fixture", "API_TOKEN=never-display"],
                           "Cmd": ["/app/demo"], "Entrypoint": None, "Labels": {}, "Volumes": {},
                           "WorkingDir": "/app", "ExposedPorts": {"8080/tcp": {}}},
                "HostConfig": {"Privileged": False, "NetworkMode": "bridge", "Binds": [],
                               "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0}, "PortBindings": {},
                               "CapAdd": [], "SecurityOpt": [], "ReadonlyRootfs": True},
                "Mounts": [], "NetworkSettings": {"Networks": {"bridge": {}}},
                "State": {"Running": False, "Paused": False, "Restarting": False, "Status": "exited",
                          "StartedAt": "2026-01-01T00:00:00Z"}, "RestartCount": 0,
                "SizeRw": 4096, "SizeRootFs": 16384}

    def _call(self, operation, *args):
        self.calls.append((operation, *args))
        if self.fail_next.get(operation, 0):
            self.fail_next[operation] -= 1
            raise Rejected("injected fixture engine failure")

    async def list(self):
        self._call("list")
        return [{"Id": identity, "ImageID": item["Image"]} for identity, item in sorted(self.containers.items())]

    async def image_list(self):
        self._call("image_list")
        rows = []
        for reference, item in sorted(self.images.items()):
            if item["Id"] in self.removed_images:
                continue
            rows.append({"Id": item["Id"], "RepoTags": [reference.rsplit("@", 1)[0] + ":fixture"],
                         "RepoDigests": [reference], "Size": 16384, "SharedSize": 4096,
                         "Created": 1767225600, "Labels": item.get("Labels", {})})
        if self.dangling_image not in self.removed_images:
            rows.append({"Id": self.dangling_image, "RepoTags": [], "RepoDigests": [],
                         "Size": 8192, "SharedSize": 0, "Created": 1767225600, "Labels": {}})
        return rows

    async def df(self):
        self._call("df")
        rows = await self.image_list()
        used = [item["Image"] for item in self.containers.values()]
        return {"LayersSize": sum(row["Size"] for row in rows),
                "Images": [{"Id": row["Id"], "Size": row["Size"], "SharedSize": row["SharedSize"],
                            "Containers": used.count(row["Id"])} for row in rows],
                "BuildCache": copy.deepcopy(self.build_cache)}

    async def build_prune(self):
        self._call("build_prune")
        idle = [entry for entry in self.build_cache if not entry["InUse"]]
        self.build_cache = [entry for entry in self.build_cache if entry["InUse"]]
        return {"CachesDeleted": [entry["ID"] for entry in idle],
                "SpaceReclaimed": sum(entry["Size"] for entry in idle)}

    async def info(self):
        self._call("info")
        return {"RegistryConfig": {"Mirrors": list(self.mirrors)}}

    async def image_remove(self, identity):
        self._call("image_remove", identity)
        if any(item["Image"] == identity for item in self.containers.values()):
            raise Rejected("image is in use by a container")
        known = {item["Id"] for item in self.images.values()} | {self.dangling_image}
        if identity not in known or identity in self.removed_images:
            raise Rejected("image no longer exists")
        self.removed_images.add(identity)
        for reference, item in list(self.images.items()):
            if item["Id"] == identity:
                del self.images[reference]
        return [{"Deleted": identity}]

    async def inspect(self, identity):
        self._call("inspect", identity)
        if identity not in self.containers:
            raise Rejected("container no longer exists")
        return copy.deepcopy(self.containers[identity])

    async def image(self, reference):
        self._call("image", reference)
        if reference not in self.images:
            raise Rejected("image not locally installed")
        return copy.deepcopy(self.images[reference])

    async def create(self, name, config):
        self._call("create", name)
        if any(c["Name"] == "/" + name for c in self.containers.values()):
            raise Rejected("container name collision")
        self.counter += 1
        identity = hashlib.sha256(f"fixture-container-{self.counter}".encode()).hexdigest()
        item = self._container(identity, name, config["Image"])
        item["Config"] = copy.deepcopy({k: v for k, v in config.items() if k not in {"HostConfig", "NetworkingConfig"}})
        item["HostConfig"] = copy.deepcopy(config["HostConfig"])
        self.containers[identity] = item
        return {"Id": identity}

    async def rename(self, identity, name):
        self._call("rename", identity, name)
        if any(i != identity and c["Name"] == "/" + name for i, c in self.containers.items()):
            raise Rejected("container name collision")
        self.containers[identity]["Name"] = "/" + name

    async def action(self, identity, action):
        self._call(action, identity)
        state = self.containers[identity]["State"]
        state.update(Running=action != "stop", Status="exited" if action == "stop" else "running")
        if action != "stop":
            self.counter += 1
            state["StartedAt"] = f"2026-01-01T00:00:{self.counter:02d}Z"

    async def stats(self, identity):
        self._call("stats", identity)
        return {"read": "2026-01-01T00:00:00Z", "cpu_stats": {"cpu_usage": {"total_usage": 0},
                "system_cpu_usage": 0, "online_cpus": 8}, "memory_stats": {"usage": 0, "limit": 1024**3},
                "networks": {}, "blkio_stats": {"io_service_bytes_recursive": []}}

    async def remove(self, identity):
        self._call("remove", identity)
        if self.before_remove:
            self.before_remove(self, identity)
        if self.containers[identity]["State"]["Running"]:
            raise Rejected("active container cannot be removed")
        del self.containers[identity]


class Containers:
    TTL = 30
    MAX_COUNTER = 2**53 - 1

    def __init__(self, store: Store, fixture: bool = False):
        self.store, self.fixture = store, fixture
        self.engine = FixtureEngine() if fixture else Engine()
        self.clock = time.monotonic
        self.wall_clock = time.time
        self.plans = {}
        self.counter = 0
        self.lock = asyncio.Lock()
        self.inventory_lock = asyncio.Lock()
        self.inventory_source = None
        self.inventory_checked = -math.inf
        self.sample_lock = asyncio.Lock()
        self.sample_at = -math.inf
        self.sample_cache = None
        self.previous_stats = {}
        if fixture:
            self.store.write("managed-inventory.json", {"complete": True, "ids": [MANAGED_ID]})
            self.store.write("images.json", {"arm64": [FIXTURE_IMAGE, FIXTURE_NEW_IMAGE]})

    # CLI 5.6.0 uses v1 addons (bare `ha addons`, NOT `ha addons list`).
    # Supervisor 8ee64eb9 defines exactly these plugin container names.
    PLUGINS = ("cli", "dns", "audio", "multicast", "observer")
    INVENTORY_TTL = 30
    SAMPLE_INTERVAL = 2
    SNAPSHOT_TIMEOUT = 14
    ENGINE_BATCH_TIMEOUT = 6

    async def _items(self):
        listing = await self.engine.list()
        if type(listing) is not list or len(listing) > 256:
            raise Rejected("container inventory limit exceeded")
        identities = [text(entry["Id"], ID_PATTERN, 64) for entry in listing]
        if len(set(identities)) != len(identities):
            raise Rejected("ambiguous Docker inventory")
        gate = asyncio.Semaphore(8)

        async def inspect(identity):
            async with gate:
                item = await self.engine.inspect(identity)
                if type(item) is not dict or item.get("Id") != identity:
                    raise Rejected("Docker identity mismatch")
                return item

        return await _gather(*(inspect(identity) for identity in sorted(identities)))

    @staticmethod
    def _slugs(rows):
        if type(rows) is not list or len(rows) > 128:
            raise Rejected("installed addon list unavailable")
        result = {}
        for row in rows:
            slug = text(row["slug"], r"[a-z0-9][a-z0-9_-]{0,79}", 80)
            if slug == "self" or slug in result:
                raise Rejected("ambiguous addon list")
            result[slug] = text(row["version"], r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", 128)
        return result

    @classmethod
    def _authority(cls, sources):
        fields(sources, {"supervisor", "core", "addons", *cls.PLUGINS},
               {"supervisor", "core", "addons", *cls.PLUGINS})
        supervisor = sources["supervisor"]
        if supervisor.get("arch") != "aarch64" or type(supervisor.get("healthy")) is not bool:
            raise Rejected("Supervisor authority unavailable")
        addons = cls._slugs(sources["addons"].get("addons"))
        if cls._slugs(supervisor.get("addons")) != addons:
            raise Rejected("Supervisor/addons inventories disagree")
        versions = {}
        for key in ("supervisor", "core", *cls.PLUGINS):
            if key in cls.PLUGINS and cls._plugin_absent(sources[key]):
                continue
            try:
                versions[key] = text(sources[key]["version"], r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", 128)
            except (Rejected, KeyError, TypeError):
                raise Rejected(f"public {key} version unavailable") from None
        core_image = text(sources["core"]["image"], r"[a-z0-9][a-z0-9./_-]{0,180}", 181)
        return {"versions": versions, "addons": addons, "core_image": core_image}

    @classmethod
    def _managed_ids(cls, authority, items):
        names = {}
        for item in items:
            name = text(item["Name"], r"/[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", 102)
            if name in names:
                raise Rejected("ambiguous Docker container names")
            names[name] = item
        expected = [("/hassio_supervisor", authority["versions"]["supervisor"], "ghcr.io/home-assistant/aarch64-hassio-supervisor"),
                    ("/homeassistant", authority["versions"]["core"], authority["core_image"])]
        expected += [(f"/hassio_{plugin}", authority["versions"][plugin], None)
                     for plugin in cls.PLUGINS if plugin in authority["versions"]]
        for slug, version in authority["addons"].items():
            matches = [name for name in (f"/addon_{slug}", f"/app_{slug}") if name in names]
            if len(matches) != 1:
                raise Rejected("installed addon Docker identity unavailable/ambiguous")
            expected.append((matches[0], version, None))
        ids = set()
        for name, version, repository in expected:
            item = names.get(name)
            if item is None:
                raise Rejected("managed Docker identity missing")
            config = item["Config"]
            labels = config.get("Labels") or {}
            # HAOS 18.5 deliberately runs Supervisor via its :latest alias.
            # Its immutable container image ID and io.hass.version metadata must
            # still match the public CLI; a mutable tag alone proves nothing.
            image = config.get("Image", "")
            tag = image.rsplit(":", 1)[-1]
            valid_tag = tag == version or (name == "/hassio_supervisor" and tag == "latest")
            if (labels.get("io.hass.version") != version or labels.get("io.hass.arch") != "aarch64"
                    or not re.fullmatch(r"sha256:[a-f0-9]{64}", item.get("Image", ""))
                    or ":" not in image or not valid_tag
                    or (repository is not None and image.rsplit(":", 1)[0] != repository)):
                raise Rejected("CLI and managed Docker metadata disagree")
            state = item["State"]
            if state.get("Paused") or state.get("Restarting"):
                raise Rejected("managed Docker identity is transitional")
            ids.add(item["Id"])
        # Orphans/builders/reserved labels remain protected even when absent from
        # the installed app list. Metadata can only DENY, never prove independence.
        ids.update(item["Id"] for item in items if cls.managed_metadata(item)
                   and (not item["Name"].startswith("/rock5b-backup-")
                        or cls.managed_metadata({**item, "Name": "/independent"})))
        # Manager rollback names deny adoption, but are not HA-owned identities.
        # Their exact private transaction fingerprints still gate every restore.
        return sorted(ids)

    async def ensure_inventory(self, force=False):
        if self.fixture:
            ids, reason = self._inventory()
            return {"ok": reason is None, "complete": reason is None, "count": len(ids), "reason": reason}
        async with self.inventory_lock:
            ids, reason = self._inventory()
            if not force and self.clock() - self.inventory_checked < (15 if reason is None else 2):
                return {"ok": reason is None, "complete": reason is None, "count": len(ids), "reason": reason}
            self.inventory_checked = self.clock()
            # Immediately revoke previous authority on refresh, including cancellation.
            self.store.write("managed-inventory.json", {"complete": False, "ids": []})
            try:
                async with asyncio.timeout(12):
                    if self.inventory_source is None:
                        raise Rejected("public CLI inventory source unavailable")
                    before = self._authority(await self.inventory_source())
                    items = await self._items()
                    after = self._authority(await self.inventory_source())
                    current = await self._items()
                    if (before != after or [self.fingerprint(item) for item in items]
                            != [self.fingerprint(item) for item in current]):
                        raise Rejected("managed inventory changed during refresh")
                    ids = self._managed_ids(after, current)
                    now = self.wall_clock()
                    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                    if not boot:
                        raise Rejected("current boot identity unavailable")
                    self.store.write("managed-inventory.json", {"complete": True, "boot_id": boot,
                                     "generated_at": now, "expires_at": now + self.INVENTORY_TTL, "ids": ids})
                    return {"ok": True, "complete": True, "count": len(ids), "ttl": self.INVENTORY_TTL}
            except (Rejected, OSError, TimeoutError, KeyError, TypeError, AttributeError) as exc:
                reason = str(exc) if isinstance(exc, Rejected) else "public CLI/Docker component missing, timed out or malformed"
                return {"ok": False, "complete": False,
                        "reason": f"managed inventory incomplete: {reason}; all unproven containers remain unknown"}

    def _token(self, kind: str) -> str:
        if self.counter >= self.MAX_COUNTER:
            raise Rejected("operation counter exhausted")
        self.counter += 1
        token = f"{kind}-{self.counter:06d}" if self.fixture else secrets.token_urlsafe(24)
        # Bound memory, discard expired plans and never allow token reuse.
        self.plans = {key: value for key, value in self.plans.items() if value["expires"] > self.clock()}
        if len(self.plans) >= 128:
            raise Rejected("too many pending previews")
        return token

    def _inventory(self):
        try:
            data = self.store.read("managed-inventory.json", {})
            if type(data) is not dict or data.get("complete") is not True or type(data.get("ids")) is not list:
                raise Rejected("managed inventory incomplete")
            ids = {text(value, ID_PATTERN, 64) for value in data["ids"]}
            if not self.fixture:
                now = self.wall_clock()
                boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                if (data.get("boot_id") != boot or type(data.get("generated_at")) not in (int, float)
                        or type(data.get("expires_at")) not in (int, float)
                        or not math.isfinite(data["generated_at"]) or not math.isfinite(data["expires_at"])
                        or not now - 60 <= data["generated_at"] <= now
                        or not now < data["expires_at"] <= data["generated_at"] + 60):
                    raise Rejected("managed inventory stale or from another boot")
            return ids, None
        except (OSError, ValueError, TypeError):
            return set(), "managed inventory unavailable/stale; identity cannot be proven independent"

    @staticmethod
    def fingerprint(item: dict) -> str:
        value = {key: item.get(key) for key in ("Id", "Created", "Image", "Config", "HostConfig", "Mounts")}
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def _plugin_absent(source: dict) -> bool:
        # The Supervisor answers an optional plugin it never installed (Rock 5B has no
        # multicast) with a null version and enabled=false; it is not part of the identity.
        return source.get("version") is None and source.get("enabled") is False

    @staticmethod
    def managed_metadata(item: dict) -> bool:
        name = item.get("Name", "").lstrip("/").lower()
        if re.match(r"(?:homeassistant|hassio|addon|app|haos|rock5b-backup)(?:$|[_-])", name):
            return True
        labels = item.get("Config", {}).get("Labels") or {}
        return any(re.match(r"(?:io\.hass|io\.homeassistant|org\.home-assistant|com\.docker\.compose)(?:\.|$)", key.lower())
                   for key in labels)

    @staticmethod
    def safety_reason(item: dict):
        config, host = item.get("Config", {}), item.get("HostConfig", {})
        user = config.get("User", "")
        if (not re.fullmatch(r"[0-9]{1,10}(?::[0-9]{1,10})?", user)
                or any(not 0 < int(part) < 2**31 for part in user.split(":"))):
            return "only explicit nonzero numeric container users/groups are supported"
        if host.get("Runtime") not in (None, "", "runc") or host.get("Isolation") not in (None, "", "default"):
            return "custom container runtime/isolation cannot be verified"
        if host.get("Privileged") or host.get("CapAdd") or host.get("Devices") or host.get("DeviceRequests") or host.get("DeviceCgroupRules"):
            return "privileged/capability/device access is prohibited"
        # Reject all mappings, not just obvious paths: symlink/volume aliases can
        # otherwise hide root, Docker, boot, HA/OTA data or active logs.
        if host.get("Binds") or host.get("Mounts") or item.get("Mounts") or config.get("Volumes") or host.get("VolumesFrom"):
            return "bind/volume/device data mappings are not proven independent; readonly"
        if host.get("NetworkMode", "bridge") not in {"bridge", "default", "none"}:
            return "host/container/custom network recreation not supported"
        if any(host.get(key) not in (None, "", "private") for key in ("PidMode", "IpcMode", "UTSMode", "UsernsMode", "CgroupnsMode")):
            return "shared namespaces are prohibited"
        if host.get("SecurityOpt") or host.get("Sysctls") or host.get("CgroupParent") or host.get("AutoRemove") or host.get("ContainerIDFile"):
            return "security overrides/auto-remove/external control paths unsupported"
        if host.get("RestartPolicy", {}).get("Name", "no") != "no":
            return "automatic restart policy cannot be safely retained as a rollback container"
        networks = item.get("NetworkSettings", {}).get("Networks", {})
        if set(networks) - {"bridge", "none"}:
            return "custom network configuration cannot be reproduced safely"
        if any(endpoint.get(key) for endpoint in networks.values()
               for key in ("IPAMConfig", "Aliases", "Links", "DriverOpts")):
            return "custom network endpoints cannot be reproduced safely"
        return None

    def _classification(self, item: dict):
        ids, unavailable = self._inventory()
        if item["Id"] in ids or self.managed_metadata(item):
            return "managed", "HA-managed/reserved metadata; use HA CLI, never Docker reconstruction"
        if unavailable:
            return "unknown", unavailable
        unsafe = self.safety_reason(item)
        if unsafe:
            return "independent", unsafe
        records = self.store.read("adoptions.json", {})
        record = records.get(item["Id"])
        if record and record.get("fingerprint") == self.fingerprint(item) and record.get("name") == item["Name"]:
            return "adopted", None
        return "independent", "explicit adoption required; changed metadata invalidates previous adoption"

    def _view(self, item):
        kind, reason = self._classification(item)
        actions = ["inspect"]
        if kind == "adopted" and not reason:
            actions += ["stop", "restart"] if item["State"]["Running"] else ["start"]
            protected = [t for t in self._transactions().values()
                         if item["Id"] in {t["old_id"], t.get("new_id")} and t["status"] != "restored"]
            actions += ["rollback"] if protected else ["preview", "rebuild"]
        elif kind == "independent" and not self.safety_reason(item):
            actions.append("adopt")
        # Environment VALUES, label values, command arguments and raw inspect
        # are never returned to the browser, including after config backups.
        return {"id": item["Id"], "name": item.get("Name", "").lstrip("/"),
                "status": (item.get("State") or {}).get("Status", "unknown"),
                "health": ((item.get("State") or {}).get("Health") or {}).get("Status", "not_configured"),
                "restart_count": item.get("RestartCount"),
                "image": item.get("Config", {}).get("Image"), "classification": kind,
                "readonly": reason is not None, "reason": reason or "explicitly adopted independent container",
                "category": "independent" if kind == "adopted" else "managed" if kind == "managed" else "unknown",
                "actions": actions,
                "env": [{"name": text(value.split("=", 1)[0], r"[A-Za-z_][A-Za-z0-9_]*", 128), "value": "***"}
                        for value in item.get("Config", {}).get("Env", [])],
                "rollback": "container/image only; no data rollback guarantee"}

    @staticmethod
    def _counter(value):
        if type(value) is not int or not 0 <= value < 2**64:
            raise Rejected("invalid Engine resource counter")
        return value

    @classmethod
    def _stats_values(cls, stats):
        cpu = stats["cpu_stats"]
        memory = stats["memory_stats"]
        networks = stats.get("networks")
        block = stats["blkio_stats"].get("io_service_bytes_recursive")
        # Missing cgroup metrics are unknown, not synthetic zero measurements.
        totals = {"cpu": cls._counter(cpu["cpu_usage"]["total_usage"]),
                  "system": cls._counter(cpu["system_cpu_usage"]),
                  "cpus": integer(cpu["online_cpus"], 1, 1024),
                  "memory_bytes": cls._counter(memory["usage"]),
                  "memory_limit_bytes": cls._counter(memory["limit"]),
                  "net_rx_bytes": None, "net_tx_bytes": None, "block_read_bytes": None, "block_write_bytes": None}
        if type(networks) is dict:
            totals.update(net_rx_bytes=0, net_tx_bytes=0)
            for interface in networks.values():
                totals["net_rx_bytes"] += cls._counter(interface["rx_bytes"])
                totals["net_tx_bytes"] += cls._counter(interface["tx_bytes"])
        if type(block) is list:
            totals.update(block_read_bytes=0, block_write_bytes=0)
            for entry in block:
                if entry.get("op", "").lower() in {"read", "write"}:
                    totals[f"block_{entry['op'].lower()}_bytes"] += cls._counter(entry["value"])
        totals["read"] = datetime.fromisoformat(stats["read"].replace("Z", "+00:00")).timestamp()
        return totals

    async def _resources(self, item):
        identity = item["Id"]
        state = item["State"]
        health = (state.get("Health") or {}).get("Status", "not_configured")
        if health not in {"healthy", "unhealthy", "starting", "not_configured"}:
            health = "unknown"
        base = {"health": health, "restarts": item.get("RestartCount"), "source": "docker-engine", "sample_time": None,
                "cpu_percent": None, "memory_bytes": None, "memory_limit_bytes": None,
                "net_rx_bytes": None, "net_tx_bytes": None, "block_read_bytes": None, "block_write_bytes": None,
                "net_rx_bytes_per_second": None, "net_tx_bytes_per_second": None,
                "block_read_bytes_per_second": None, "block_write_bytes_per_second": None}
        if not state.get("Running"):
            self.previous_stats.pop(identity, None)
            return {**base, "status": "stopped", "reason": "container stopped; no live Engine stats"}
        try:
            async with asyncio.timeout(3):
                current = self._stats_values(await self.engine.stats(identity))
                current["monotonic"] = self.clock()
            previous = self.previous_stats.get(identity)
            self.previous_stats[identity] = (item.get("Image"), state.get("StartedAt"), current)
            result = {**base, **{key: current[key] for key in base if key in current},
                      "sample_time": current["read"],
                      "status": "warming", "reason": "CPU/rates require two shared Engine samples"}
            if previous and previous[:2] == (item.get("Image"), state.get("StartedAt")):
                old = previous[2]
                elapsed = current["monotonic"] - old["monotonic"]
                delta_system = current["system"] - old["system"]
                delta_cpu = current["cpu"] - old["cpu"]
                if 0 < elapsed <= 30 and delta_system > 0 and delta_cpu >= 0:
                    result.update(cpu_percent=delta_cpu / delta_system * current["cpus"] * 100,
                                  status="ok", reason="two shared Engine samples; CPU may exceed 100%")
                    for key in ("net_rx_bytes", "net_tx_bytes", "block_read_bytes", "block_write_bytes"):
                        if current[key] is not None and old[key] is not None and current[key] >= old[key]:
                            result[key + "_per_second"] = (current[key] - old[key]) / elapsed
            return result
        except (Rejected, TimeoutError, OSError, KeyError, ValueError, TypeError, AttributeError):
            self.previous_stats.pop(identity, None)
            return {**base, "status": "unknown", "reason": "bounded Engine stats unavailable or malformed"}

    async def snapshot(self):
        async with self.sample_lock:
            if self.sample_cache is not None and self.clock() - self.sample_at < self.SAMPLE_INTERVAL:
                return copy.deepcopy(self.sample_cache)
            try:
                async with asyncio.timeout(self.SNAPSHOT_TIMEOUT):
                    await self.ensure_inventory()
                    async with asyncio.timeout(self.ENGINE_BATCH_TIMEOUT):
                        items = await self._items()
                        gate = asyncio.Semaphore(8)

                        async def sample(item):
                            async with gate:
                                return {**self._view(item), "resources": await self._resources(item)}

                        result = await _gather(*(sample(item) for item in items))
                    self.previous_stats = {key: value for key, value in self.previous_stats.items()
                                           if key in {item["Id"] for item in items}}
            except (Rejected, OSError, TimeoutError, KeyError, TypeError, AttributeError):
                self.previous_stats.clear()
                result = [{"id": "docker", "readonly": True, "status": "unavailable",
                           "reason": "Docker unavailable or snapshot deadline exceeded"}]
            self.sample_at = self.clock()
            self.sample_cache = copy.deepcopy(result)
            return result

    def approved_images(self):
        approved = self.store.read("images.json", {}).get("arm64", [])
        if type(approved) is not list:
            raise Rejected("approved image policy unavailable")
        images = []
        for reference in approved[:64]:
            if isinstance(reference, str) and re.fullmatch(IMAGE_PATTERN, reference):
                images.append({"reference": reference})
        return {"ok": True, "images": images,
                "reason": "local ARM64 digest allowlist; mutable tags and implicit pulls are prohibited"}

    async def inspect(self, identity: str):
        await self.ensure_inventory()
        view = self._view(await self.engine.inspect(text(identity, ID_PATTERN, 64)))
        return {"ok": True, **view, "container": copy.deepcopy(view)}

    async def _adopted(self, identity):
        await self.ensure_inventory()
        item = await self.engine.inspect(text(identity, ID_PATTERN, 64))
        kind, reason = self._classification(item)
        if kind != "adopted" or reason:
            raise Rejected(reason or "container not adopted")
        if item["State"].get("Paused") or item["State"].get("Restarting"):
            raise Rejected("container has transitional state")
        return item

    async def adopt(self, identity: str, confirm: bool):
        if confirm is not True:
            raise Rejected("explicit adoption confirmation required")
        async with self.lock:
            await self.ensure_inventory()
            self.sample_cache = None
            item = await self.engine.inspect(text(identity, ID_PATTERN, 64))
            ids, unavailable = self._inventory()
            if unavailable:
                return readonly(unavailable)
            if identity in ids or self.managed_metadata(item):
                return readonly("managed containers cannot be adopted; labels cannot spoof independence")
            reason = self.safety_reason(item)
            if reason:
                return readonly(reason)
            records = self.store.read("adoptions.json", {})
            records[identity] = {"fingerprint": self.fingerprint(item), "name": item["Name"]}
            self.store.write("adoptions.json", records)
            return {"ok": True, "container": self._view(item)}

    async def action(self, identity: str, action: str):
        if action not in {"start", "stop", "restart"}:
            raise Rejected("unsupported container action")
        async with self.lock:
            item = await self._adopted(identity)
            if action == "restart" and not item["State"]["Running"]:
                raise Rejected("restart requires a running container")
            self.sample_cache = None
            try:
                await self.engine.action(identity, action)
                actual = await self._adopted(identity)
            except (Rejected, OSError, TimeoutError):
                return {"status": "unknown", "reason": "Engine action/readback unavailable; inspect before retrying"}
            state = actual["State"]
            if (state.get("Running") != (action != "stop") or state.get("Paused") or state.get("Restarting")
                    or (action == "restart" and (not state.get("StartedAt") or not item["State"].get("StartedAt")
                        or state["StartedAt"] == item["State"]["StartedAt"]))):
                return {"status": "unknown", "reason": "container action completion not proven by Engine state/start-time readback"}
            return {"ok": True, "container": self._view(actual)}

    async def _image(self, reference):
        text(reference, IMAGE_PATTERN, 256)
        approved = self.store.read("images.json", {}).get("arm64", [])
        if reference not in approved:
            raise Rejected("image digest not approved by local ARM64 policy")
        image = await self.engine.image(reference)
        if (image.get("Architecture") != "arm64" or image.get("Os") != "linux"
                or reference not in image.get("RepoDigests", [])):
            raise Rejected("local image is not the approved Linux ARM64 digest")
        return image

    async def preview(self, identity: str, image: str):
        async with self.lock:
            old = await self._adopted(identity)
            if any(identity in {t["old_id"], t.get("new_id")} and t["status"] != "restored"
                   for t in self._transactions().values()):
                raise Rejected("container already protected by a pending rollback transaction")
            await self._image(image)  # Never implicitly pull or trust a mutable tag.
            token = self._token("rebuild")
            self.plans[token] = {"kind": "rebuild", "id": identity, "image": image,
                                 "fingerprint": self.fingerprint(old), "running": old["State"]["Running"],
                                 "expires": self.clock() + self.TTL}
            return {"ok": True, "supported": True, "can_rebuild": True, "token": token, "ttl": self.TTL, "id": identity, "image": image,
                    "rollback": "retained old container/image; no data rollback guarantee"}

    def _consume(self, token, kind):
        text(token, r"[A-Za-z0-9_-]{1,100}", 100)
        plan = self.plans.pop(token, None)
        if not plan or plan["kind"] != kind or plan["expires"] <= self.clock():
            raise Rejected("preview expired, consumed or invalid")
        return plan

    def _transactions(self):
        return self.store.read("rebuilds.json", {})

    def _save_transaction(self, key, transaction):
        records = self._transactions()
        records[key] = transaction
        self.store.write("rebuilds.json", records)

    async def _restore(self, transaction):
        # No new arbitrary create is used for rollback: keep the exact old object,
        # image, writable layer and complete config. Recheck its fingerprint.
        await self.ensure_inventory()
        self.sample_cache = None
        old = await self.engine.inspect(transaction["old_id"])
        if self.fingerprint(old) != transaction["fingerprint"]:
            raise Rejected("retained rollback container changed")
        ids, unavailable = self._inventory()
        if unavailable or old["Id"] in ids:
            raise Rejected("managed inventory cannot prove safe rollback")
        if (old["Name"] not in {"/" + transaction["name"], "/" + transaction["backup_name"]}
                or self.safety_reason(old)):
            raise Rejected("retained container identity/configuration changed")
        if transaction.get("new_id"):
            new = await self.engine.inspect(transaction["new_id"])
            if new["Name"] != "/" + transaction["name"] or self.fingerprint(new) != transaction.get("new_fingerprint"):
                raise Rejected("replacement changed; manual recovery required")
            if self.managed_metadata(new) or new["Id"] in ids or self.safety_reason(new):
                raise Rejected("replacement is not proven independent")
            if new["State"]["Running"]:
                await self.engine.action(new["Id"], "stop")
            await self.engine.remove(new["Id"])
        if old["Name"] != "/" + transaction["name"]:
            await self.engine.rename(old["Id"], transaction["name"])
        if old["State"]["Running"] != transaction["running"]:
            await self.engine.action(old["Id"], "start" if transaction["running"] else "stop")
        actual = await self.engine.inspect(old["Id"])
        if (actual["Name"] != "/" + transaction["name"] or actual["State"]["Running"] != transaction["running"]
                or self.fingerprint(actual) != transaction["fingerprint"]):
            raise Rejected("rollback readback failed")
        records = self.store.read("adoptions.json", {})
        records.pop(transaction.get("new_id"), None)
        records[old["Id"]] = {"name": actual["Name"], "fingerprint": self.fingerprint(actual)}
        self.store.write("adoptions.json", records)

    async def rebuild(self, token: str):
        async with self.lock:
            plan = self._consume(token, "rebuild")
            old = await self._adopted(plan["id"])
            if self.fingerprint(old) != plan["fingerprint"] or old["State"]["Running"] != plan["running"]:
                raise Rejected("container changed after preview")
            image_info = await self._image(plan["image"])
            if self.clock() >= plan["expires"]:
                raise Rejected("rebuild preview expired during preflight")
            name = text(old["Name"].lstrip("/"), r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", 101)
            backup_name = f"rock5b-backup-{old['Id'][:12]}-{hashlib.sha256(token.encode()).hexdigest()[:16]}"
            transaction = {"old_id": old["Id"], "name": name, "backup_name": backup_name, "fingerprint": self.fingerprint(old),
                           "running": old["State"]["Running"], "backup": copy.deepcopy(old), "status": "prepared"}
            self._save_transaction(token, transaction)  # Complete unmasked inspect, private 0600 state only.
            try:
                if transaction["running"]:
                    await self.engine.action(old["Id"], "stop")
                await self.engine.rename(old["Id"], backup_name)
                transaction["status"] = "old-retained"
                self._save_transaction(token, transaction)
                # Clone complete supported configuration; never accept browser-supplied
                # Docker fields. Unsupported namespace/mount/restart policy is readonly.
                config = copy.deepcopy(old["Config"])
                config["Image"] = plan["image"]
                config["HostConfig"] = copy.deepcopy(old["HostConfig"])
                created = await self.engine.create(name, config)
                transaction["new_id"] = text(created["Id"], ID_PATTERN, 64)
                new = await self.engine.inspect(transaction["new_id"])
                transaction["new_fingerprint"] = self.fingerprint(new)
                transaction["status"] = "replacement-created"
                self._save_transaction(token, transaction)
                if transaction["running"]:
                    await self.engine.action(new["Id"], "start")
                actual = await self.engine.inspect(new["Id"])
                if (actual["State"]["Running"] != transaction["running"]
                        or actual["Name"] != "/" + name or actual["Image"] != image_info.get("Id")
                        or actual["Config"].get("Image") != plan["image"]
                        or self.safety_reason(actual) or self.managed_metadata(actual)):
                    raise Rejected("replacement image/configuration/state readback failed")
                records = self.store.read("adoptions.json", {})
                records.pop(old["Id"], None)
                records[new["Id"]] = {"fingerprint": self.fingerprint(actual), "name": actual["Name"]}
                self.store.write("adoptions.json", records)
                transaction["status"] = "complete"
                self._save_transaction(token, transaction)
                return {"ok": True, "id": new["Id"], "rollback_token": token,
                        "data_rollback": False, "old_image_retained": True}
            except BaseException as exc:
                try:
                    await asyncio.shield(self._restore(transaction))
                    transaction["status"] = "restored"
                    restored = True
                except (OSError, Rejected):
                    transaction["status"] = "recovery-required"
                    restored = False
                self._save_transaction(token, transaction)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                return {"ok": False, "restored": restored, "rollback_token": token,
                        "reason": "rebuild failed; old container restored" if restored else "rebuild failed; manual recovery required",
                        "data_rollback": False}

    async def rollback(self, token: str):
        text(token, r"[A-Za-z0-9_-]{1,100}", 100)
        async with self.lock:
            transaction = self._transactions().get(token)
            if not transaction or transaction["status"] not in {"complete", "recovery-required", "replacement-created", "old-retained", "prepared"}:
                raise Rejected("no pending rollback transaction")
            await self._restore(transaction)
            transaction["status"] = "restored"
            self._save_transaction(token, transaction)
            return {"ok": True, "id": transaction["old_id"], "data_rollback": False}

    async def disk_preview(self, identities: list[str]):
        if type(identities) is not list or not 1 <= len(identities) <= 32 or len(set(identities)) != len(identities):
            raise Rejected("cleanup requires unique explicit full container IDs")
        async with self.lock:
            items, total = [], 0
            for identity in identities:
                item = await self._adopted(identity)
                if item["State"]["Running"] or item["State"]["Status"] not in {"exited", "created"}:
                    raise Rejected("cleanup only permits adopted stopped containers")
                # Retained rollback objects and replacements are excluded until
                # their transactions are restored or explicitly retired outside this API.
                if any(identity in {t["old_id"], t.get("new_id")} and t["status"] != "restored"
                       for t in self._transactions().values()):
                    raise Rejected("container protected by rollback transaction")
                size = max(0, int(item.get("SizeRw", 0)))
                items.append({"id": identity, "fingerprint": self.fingerprint(item), "bytes": size})
                total += size
            token = self._token("cleanup")
            self.plans[token] = {"kind": "cleanup", "items": items, "expires": self.clock() + self.TTL}
            return {"ok": True, "token": token, "ttl": self.TTL, "ids": identities,
                    "items": [{"type": "stopped_container", "id": entry["id"], "reclaimable_bytes": entry["bytes"]}
                              for entry in items],
                    "estimated_bytes": total, "scope": "stopped adopted containers only; no volumes/images/prune/log deletion"}

    async def disk_clean(self, token: str):
        async with self.lock:
            plan = self._consume(token, "cleanup")
            removed = []
            try:
                before = self._data_free()
            except OSError:
                before = None
            try:
                for entry in plan["items"]:
                    if self.clock() >= plan["expires"]:
                        raise Rejected("cleanup preview expired")
                    item = await self._adopted(entry["id"])
                    if (self.fingerprint(item) != entry["fingerprint"] or item["State"]["Running"]
                            or item["State"]["Status"] not in {"exited", "created"}):
                        raise Rejected("cleanup target changed since preview")
                    if any(entry["id"] in {t["old_id"], t.get("new_id")} and t["status"] != "restored"
                           for t in self._transactions().values()):
                        raise Rejected("cleanup target acquired rollback protection")
                    if self.clock() >= plan["expires"]:
                        raise Rejected("cleanup preview expired during target recheck")
                    await self.engine.remove(entry["id"])  # No force: engine enforces final race boundary.
                    removed.append(entry["id"])
                    records = self.store.read("adoptions.json", {})
                    records.pop(entry["id"], None)
                    self.store.write("adoptions.json", records)
            except (Rejected, OSError):
                return {"ok": False, "removed": removed, "reason": "cleanup stopped: target changed, expired or engine refused deletion"}
            result = {"ok": True, "removed": removed}
            # Container writable layers are outside image accounting (`docker system df`
            # only sums image layers and build cache), so read the data mount back.
            if before is not None:
                try:
                    after = self._data_free()
                except OSError:
                    after = None
                result["free_bytes"] = after
                if after is not None:
                    result["freed_bytes"] = max(0, after - before)
            return result

    def _data_free(self):
        for row in self.disks():
            if row.get("id") == "data" and type(row.get("free_bytes")) is int:
                return row["free_bytes"]
        raise OSError("data mount usage unavailable")

    async def disk_scan(self):
        """Discovery preview: build cache, dangling images and images no container references.

        Protection rules are the ones of the image inventory (container in use, HA
        system image, locally approved digest, rollback transaction). Nothing is deleted.
        """
        async with self.lock:
            usage = _usage(await self.engine.df())
            rows = await self._image_rows()
            items, total, protected = [], 0, []
            if usage["build_cache_entries"]:
                items.append({"type": "build_cache", "id": "buildkit", "count": usage["build_cache_entries"],
                              "reclaimable_bytes": usage["build_cache_bytes"]})
                total += usage["build_cache_bytes"]
            for row in rows:
                if row["protected"]:
                    if len(protected) < 64:
                        protected.append({"id": row["id"], "tags": row["tags"][:4],
                                          "size_bytes": row["size_bytes"], "reason": row["reason"]})
                    continue
                item = {"type": "dangling_image" if not row["tags"] else "unused_image", "id": row["id"],
                        "tags": row["tags"][:4], "size_bytes": row["size_bytes"], "shared_bytes": row["shared_bytes"],
                        "reclaimable_bytes": max(0, row["size_bytes"] - row["shared_bytes"])}
                items.append(item)
                total += item["reclaimable_bytes"]
            token = self._token("disk_scan")
            self.plans[token] = {"kind": "disk_scan", "expires": self.clock() + self.TTL,
                                 "cache": any(item["type"] == "build_cache" for item in items),
                                 "items": [self._scan_fingerprint(item) for item in items]}
            return {"ok": True, "token": token, "ttl": self.TTL, "items": items, "estimated_bytes": total,
                    "usage": {"layers_bytes": usage["layers_bytes"],
                              "build_cache_bytes": usage["build_cache_bytes"]},
                    "protected": protected,
                    "scope": "构建缓存、悬空镜像、未被任何容器引用且未受保护的镜像；不含容器、卷与日志；删除不可回滚"}

    @staticmethod
    def _scan_fingerprint(item):
        return {"type": item["type"], "id": item["id"],
                "fingerprint": hashlib.sha256(json.dumps(
                    [item["type"], item.get("tags"), item["reclaimable_bytes"]],
                    sort_keys=True).encode()).hexdigest()}

    async def disk_prune(self, token: str):
        """Run the previewed cleanup and read actual usage back with `docker system df`."""
        async with self.lock:
            plan = self._consume(token, "disk_scan")
            before = _usage(await self.engine.df())
            removed, reclaimed, failure = [], 0, None
            try:
                rows = {row["id"]: row for row in await self._image_rows()}
                for entry in plan["items"]:
                    if entry["type"] == "build_cache":
                        continue
                    if self.clock() >= plan["expires"]:
                        raise Rejected("cleanup preview expired")
                    row = rows.get(entry["id"])
                    if row is None:
                        continue  # Disappeared since preview; nothing to delete.
                    item = {"type": entry["type"], "id": row["id"], "tags": row["tags"][:4],
                            "reclaimable_bytes": max(0, row["size_bytes"] - row["shared_bytes"])}
                    if row["protected"] or self._scan_fingerprint(item)["fingerprint"] != entry["fingerprint"]:
                        raise Rejected("cleanup target changed or acquired protection")
                    await self.engine.image_remove(entry["id"])  # force=false: engine refuses images in use.
                    removed.append({"type": entry["type"], "id": entry["id"]})
                if plan["cache"] and self.clock() < plan["expires"]:
                    result = await self.engine.build_prune()
                    if type(result) is not dict:
                        raise Rejected("build cache prune response malformed")
                    reclaimed = _bytes(result.get("SpaceReclaimed"))
                    removed.append({"type": "build_cache", "id": "buildkit", "reclaimable_bytes": reclaimed})
            except (Rejected, OSError) as exc:
                failure = str(exc) if isinstance(exc, Rejected) else "engine unavailable during cleanup"
            try:
                after = _usage(await self.engine.df())
            except (Rejected, OSError) as exc:
                return {"ok": False, "status": "unknown", "removed": removed,
                        "reason": "清理已执行 %d 项，但 docker system df 回读失败，实际释放量未知" % len(removed)}
            self.sample_cache = None
            result = {"ok": not failure, "removed": removed, "freed_bytes": max(0, before["layers_bytes"] + before["build_cache_bytes"]
                                                                               - after["layers_bytes"] - after["build_cache_bytes"]),
                      "usage_before": {"layers_bytes": before["layers_bytes"], "build_cache_bytes": before["build_cache_bytes"]},
                      "usage_after": {"layers_bytes": after["layers_bytes"], "build_cache_bytes": after["build_cache_bytes"]},
                      "cache_reclaimed_bytes": reclaimed}
            if failure:
                result["reason"] = "cleanup stopped: " + failure
            return result

    IMAGE_ID = r"sha256:[a-f0-9]{64}"

    async def _image_rows(self):
        rows = await self.engine.image_list()
        if type(rows) is not list or len(rows) > 512:
            raise Rejected("image inventory limit exceeded")
        listing = await self.engine.list()
        if type(listing) is not list or len(listing) > 256:
            raise Rejected("container inventory limit exceeded")
        used = set()
        for entry in listing:
            value = entry.get("ImageID")
            if isinstance(value, str) and re.fullmatch(self.IMAGE_ID, value):
                used.add(value)
        approved = set()
        for reference in self.store.read("images.json", {}).get("arm64", [])[:64]:
            if not isinstance(reference, str) or not re.fullmatch(IMAGE_PATTERN, reference):
                continue
            try:
                item = await self.engine.image(reference)
                if isinstance(item.get("Id"), str):
                    approved.add(item["Id"])
            except Rejected:
                pass  # An approved digest that is not locally present protects nothing.
        retained = set()
        for transaction in self._transactions().values():
            if transaction.get("status") != "restored":
                image = (transaction.get("backup") or {}).get("Image")
                if isinstance(image, str) and re.fullmatch(self.IMAGE_ID, image):
                    retained.add(image)
        result = []
        for row in rows:
            identity = text(row["Id"], self.IMAGE_ID, 71)
            tags = row.get("RepoTags") or []
            if type(tags) is not list or len(tags) > 64:
                raise Rejected("invalid image tags")
            labels = row.get("Labels") or {}
            reasons = []
            if identity in used:
                reasons.append("容器使用中")
            if any(isinstance(key, str) and key.startswith("io.hass.") for key in labels):
                reasons.append("HA 系统镜像")
            if identity in approved:
                reasons.append("本地已批准镜像")
            if identity in retained:
                reasons.append("回滚事务保护")
            result.append({"id": identity, "tags": tags, "size_bytes": max(0, int(row.get("Size", 0))),
                           "shared_bytes": max(0, int(row.get("SharedSize", 0))),
                           "created": int(row.get("Created", 0)),
                           "protected": bool(reasons), "reason": "、".join(reasons) or "未被使用，可清理"})
        if len({row["id"] for row in result}) != len(result):
            raise Rejected("ambiguous image inventory")
        return result

    async def images_list(self):
        async with self.lock:
            rows = await self._image_rows()
            usage = await self.engine.df()
            layers = int(usage.get("LayersSize", 0))
            reclaimable = sum(max(0, row["size_bytes"] - row["shared_bytes"])
                              for row in rows if not row["protected"])
            return {"ok": True, "images": rows, "layers_bytes": layers, "reclaimable_bytes": reclaimable}

    async def images_preview(self, identities: list[str]):
        if type(identities) is not list or not 1 <= len(identities) <= 32 or len(set(identities)) != len(identities):
            raise Rejected("image cleanup requires unique explicit image IDs")
        async with self.lock:
            rows = {row["id"]: row for row in await self._image_rows()}
            items, total = [], 0
            for identity in identities:
                text(identity, self.IMAGE_ID, 71)
                row = rows.get(identity)
                if row is None:
                    raise Rejected("image no longer exists")
                if row["protected"]:
                    raise Rejected("image protected: " + row["reason"])
                items.append({"id": identity, "fingerprint": hashlib.sha256(
                    json.dumps([row["tags"], row["size_bytes"]], sort_keys=True).encode()).hexdigest()})
                total += max(0, row["size_bytes"] - row["shared_bytes"])
            token = self._token("image_cleanup")
            self.plans[token] = {"kind": "image_cleanup", "items": items, "expires": self.clock() + self.TTL}
            return {"ok": True, "token": token, "ttl": self.TTL, "ids": identities,
                    "items": [{"type": "dangling_image" if not rows[entry["id"]]["tags"] else "unused_image",
                               "id": entry["id"],
                               "reclaimable_bytes": max(0, rows[entry["id"]]["size_bytes"] - rows[entry["id"]]["shared_bytes"])}
                              for entry in items],
                    "estimated_bytes": total,
                    "scope": "仅未使用且未受保护的镜像；共享层按保守口径估算；删除不可回滚，可重新拉取"}

    async def images_clean(self, token: str):
        async with self.lock:
            plan = self._consume(token, "image_cleanup")
            before = int((await self.engine.df()).get("LayersSize", 0))
            rows = {row["id"]: row for row in await self._image_rows()}
            removed = []
            try:
                for entry in plan["items"]:
                    if self.clock() >= plan["expires"]:
                        raise Rejected("image cleanup preview expired")
                    row = rows.get(entry["id"])
                    fingerprint = hashlib.sha256(json.dumps(
                        [row["tags"], row["size_bytes"]], sort_keys=True).encode()).hexdigest() if row else None
                    if row is None or row["protected"] or fingerprint != entry["fingerprint"]:
                        raise Rejected("image cleanup target changed or acquired protection")
                    await self.engine.image_remove(entry["id"])
                    removed.append(entry["id"])
            except (Rejected, OSError):
                return {"ok": False, "removed": removed,
                        "reason": "image cleanup stopped: target changed, expired or engine refused deletion"}
            after = int((await self.engine.df()).get("LayersSize", 0))
            self.sample_cache = None
            return {"ok": True, "removed": removed, "freed_bytes": max(0, before - after),
                    "layers_bytes": after}

    def disks(self):
        def usage(total, free):
            used = max(0, total - free)
            return {"used_bytes": used,
                    "used_percent": round(used / total * 100, 1) if total > 0 else None}

        if self.fixture:
            total, free = 64 * 1024**3, 40 * 1024**3
            return [{"id": "data", "mount": "/mnt/data", "total_bytes": total, "free_bytes": free,
                     **usage(total, free), "readonly": True,
                     "reason": "容器清理见下方安全清理；镜像与日志清理见独立面板"}]
        result = []
        for name, path in (("data", "/mnt/data"), ("boot", "/mnt/boot"), ("overlay", "/mnt/overlay")):
            try:
                info = os.statvfs(path)
                total, free = info.f_blocks * info.f_frsize, info.f_bavail * info.f_frsize
                result.append({"id": name, "mount": path, "total_bytes": total, "free_bytes": free,
                               **usage(total, free), "readonly": True,
                               "reason": "卷与文件系统清理不提供；镜像与日志清理见独立面板"})
            except OSError:
                result.append({"id": name, "readonly": True, "reason": "mount unavailable"})
        return result
