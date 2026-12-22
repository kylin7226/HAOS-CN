"""Fixed public Supervisor method excerpts for offline tests, not production code."""

COMMIT = "d86616857913bb082ab9026feae2649bd537757b"

SELECTIONS = {
    "supervisor/os/manager.py": ("OSManager", (
        "version", "latest_version", "latest_version_unrestricted", "version_pending",
        "need_update", "board", "os_name", "slots", "_get_download_url", "_download_raucb",
        "update",
    )),
    "supervisor/updater.py": ("Updater", (
        "load", "reload", "_check_connectivity", "version_homeassistant", "version_supervisor",
        "version_hassos", "version_hassos_unrestricted", "upgrade_map_hassos", "version_cli",
        "version_dns", "version_audio", "version_observer", "version_multicast",
        "image_homeassistant", "image_supervisor", "image_cli", "image_dns", "image_audio",
        "image_observer", "image_multicast", "ota_url", "channel", "fetch_data",
    )),
    "supervisor/api/os.py": ("APIOS", (
        "_core_handles_version_pending", "info", "update",
    )),
}

SOURCES = {
    "supervisor/os/manager.py": '''class OSManager:
    @property
    def version(self) -> AwesomeVersion | None:
        """Return version of HassOS."""
        return self._version

    @property
    def latest_version(self) -> AwesomeVersion | None:
        """Return version of HassOS."""
        return self.sys_updater.version_hassos

    @property
    def latest_version_unrestricted(self) -> AwesomeVersion | None:
        """Return current latest version of HassOS for board ignoring upgrade restrictions."""
        return self.sys_updater.version_hassos_unrestricted

    @property
    def version_pending(self) -> AwesomeVersion | None:
        """Return version of an installed update that awaits a reboot to activate."""
        return self._version_pending

    @property
    def need_update(self) -> bool:
        """Return true if a HassOS update is available."""
        try:
            return (
                self.version is not None
                and self.latest_version is not None
                and self.version < self.latest_version
                and (
                    self.version_pending is None
                    or self.latest_version != self.version_pending
                )
            )
        except AwesomeVersionException, TypeError:
            return False

    @property
    def board(self) -> str | None:
        """Return board name."""
        return self._board

    @property
    def os_name(self) -> str | None:
        """Return OS name."""
        return self._os_name

    @property
    def slots(self) -> list[SlotStatus]:
        """Return status of slots."""
        if not self._slots:
            return []
        return list(self._slots.values())

    def _get_download_url(self, version: AwesomeVersion) -> str:
        raw_url = self.sys_updater.ota_url
        if raw_url is None:
            raise HassOSUpdateError("Don't have an URL for OTA updates!", _LOGGER.error)

        update_board = self.board
        update_os_name = self.os_name

        # OS version 6 and later renamed intel-nuc to generic-x86-64...
        if update_board == "intel-nuc" and version >= 6.0:
            update_board = "generic-x86-64"

        # The OS name used to be hassos before renaming to haos...
        if version < 6.0:
            update_os_name = "hassos"
        else:
            update_os_name = "haos"

        return raw_url.format(
            version=str(version), board=update_board, os_name=update_os_name
        )

    async def _download_raucb(
        self, url: str, raucb: Path, version: AwesomeVersion
    ) -> None:
        """Download rauc bundle (OTA) from URL."""
        _LOGGER.info("Fetch OTA update from %s", url)
        try:
            timeout = aiohttp.ClientTimeout(total=60 * 60, connect=180)
            async with self.sys_websession.get(url, timeout=timeout) as request:
                if request.status == 404:
                    raise HassOSUpdateVersionNotFoundError(
                        _LOGGER.warning, version=str(version), board=str(self.board)
                    )
                if request.status != 200:
                    raise HassOSUpdateError(
                        f"Error raised from OTA Webserver: {request.status}",
                        _LOGGER.error,
                    )

                # Download RAUCB file
                ota_file = await self.sys_run_in_executor(raucb.open, "wb")
                try:
                    while True:
                        chunk = await request.content.read(1_048_576)
                        if not chunk:
                            break
                        await self.sys_run_in_executor(ota_file.write, chunk)
                finally:
                    await self.sys_run_in_executor(ota_file.close)

            _LOGGER.info("Completed download of OTA update file %s", raucb)

        except (aiohttp.ClientError, TimeoutError) as err:
            # Nudge a fresh connectivity check; the probe is authoritative,
            # this error path only hints that something may be wrong.
            self.sys_supervisor.request_connectivity_check()
            raise HassOSUpdateError(
                f"Can't fetch OTA update from {url}: {err!s}", _LOGGER.error
            ) from err

        except OSError as err:
            self.sys_resolution.check_oserror(err)
            raise HassOSUpdateError(
                f"Can't write OTA file: {err!s}", _LOGGER.error
            ) from err

    @Job(
        name="os_manager_update",
        conditions=[
            JobCondition.HAOS,
            JobCondition.HEALTHY,
            JobCondition.INTERNET_SYSTEM,
            JobCondition.RUNNING,
            JobCondition.SUPERVISOR_UPDATED,
        ],
        on_condition=HassOSJobError,
        concurrency=JobConcurrency.REJECT,
    )
    async def update(self, version: AwesomeVersion | None = None) -> None:
        """Update HassOS system."""
        version = version or self.latest_version

        # Check installed version
        if not version:
            raise HassOSUpdateError(
                "No version information available, cannot update", _LOGGER.error
            )
        if version == self.version:
            raise HassOSUpdateAlreadyInstalledError(
                _LOGGER.warning, version=str(version)
            )
        if self.version_pending is not None and version == self.version_pending:
            raise HassOSUpdatePendingRebootError(_LOGGER.warning, version=str(version))

        # Fetch files from internet
        ota_url = self._get_download_url(version)
        int_ota = Path(self.sys_config.path_tmp, f"hassos-{version!s}.raucb")
        ext_ota = Path(self.sys_config.path_extern_tmp, int_ota.name)

        try:
            await self._download_raucb(ota_url, int_ota, version)
            async with self.sys_dbus.rauc.signal_completed() as signal:
                # Start listening for signals before triggering install
                # This prevents a race condition with install complete signal

                await self.sys_dbus.rauc.install(ext_ota)
                completed = await signal.wait_for_signal()

        except DBusError as err:
            raise HassOSUpdateError("Rauc communication error", _LOGGER.error) from err

        finally:
            # Also removes a partial bundle left behind by a failed download
            await self.sys_run_in_executor(partial(int_ota.unlink, missing_ok=True))

        # Update success
        if 0 in completed:
            _LOGGER.info(
                "Install of Home Assistant Operating System %s success; reboot required",
                version,
            )
            self._version_pending = version
            self.sys_resolution.create_issue(
                IssueType.REBOOT_REQUIRED,
                ContextType.SYSTEM,
                suggestions=[SuggestionType.EXECUTE_REBOOT],
            )
            return

        # Update failed
        await self.sys_dbus.rauc.update()
        _LOGGER.error(
            "Home Assistant Operating System update failed with: %s",
            self.sys_dbus.rauc.last_error,
        )
        # The failed install overwrote the target slot, so a previously
        # installed update pending activation is gone as well
        self._version_pending = None
        raise HassOSUpdateError
''',
    "supervisor/updater.py": '''class Updater:
    async def load(self) -> None:
        """Update internal data."""
        # Delay loading data by default so JobCondition.OS_SUPPORTED works.
        # Use HAOS unrestricted as indicator as this is what we need to evaluate
        # if the operating system version is supported.
        if self.sys_os.board and self.version_hassos_unrestricted is None:
            _LOGGER.info(
                "No OS update information found, force refreshing updater information"
            )
            await self.reload()

    async def reload(self) -> None:
        """Update internal data."""
        if not self.sys_supervisor.connectivity:
            # If there's no connectivity, delay version fetch until it's back
            if not self._connectivity_listener:
                _LOGGER.debug("No Supervisor connectivity, delaying version fetch")
                self._connectivity_listener = self.sys_bus.register_event(
                    BusEvent.SUPERVISOR_CONNECTIVITY_CHANGE, self._check_connectivity
                )
        else:
            # fetch_data is a detached, REJECT-concurrency job. A call while
            # one is already in-flight gets back that same task instead of
            # starting a redundant fetch, and awaiting it here surfaces the
            # real outcome instead of relying on the throttle window.
            with suppress(UpdaterError):
                if task := await self.fetch_data():
                    await task

        if self.sys_core.state == CoreState.RUNNING and self.sys_supervisor.need_update:
            await self.sys_supervisor.auto_update_supervisor()

    @property
    def version_homeassistant(self) -> AwesomeVersion | None:
        """Return latest version of Home Assistant."""
        return self._data.get(ATTR_HOMEASSISTANT)

    @property
    def version_supervisor(self) -> AwesomeVersion | None:
        """Return latest version of Supervisor."""
        return self._data.get(ATTR_SUPERVISOR)

    @property
    def version_hassos(self) -> AwesomeVersion | None:
        """Return latest version of HassOS."""
        upgrade_map = self.upgrade_map_hassos
        unrestricted = self.version_hassos_unrestricted

        # If no upgrade map exists, fall back to unrestricted version
        if not upgrade_map:
            return unrestricted

        # If we have no unrestricted version or no current OS version, return unrestricted
        if (
            not unrestricted
            or not self.sys_os.version
            or self.sys_os.version.major is None
        ):
            return unrestricted

        # A major's map entry is the minimum version needed to move past that major
        current_major = int(self.sys_os.version.major)
        if (min_in_major := upgrade_map.get(str(current_major))) and (
            self.sys_os.version < AwesomeVersion(min_in_major)
        ):
            return AwesomeVersion(min_in_major)

        # Stop at the lowest later major that has an entry
        later_majors = [
            int(major)
            for major in upgrade_map
            if major.isdigit() and int(major) > current_major
        ]
        if later_majors:
            return AwesomeVersion(upgrade_map[str(min(later_majors))])

        return unrestricted

    @property
    def version_hassos_unrestricted(self) -> AwesomeVersion | None:
        """Return latest version of HassOS ignoring upgrade restrictions."""
        return self._data.get(ATTR_HASSOS_UNRESTRICTED)

    @property
    def upgrade_map_hassos(self) -> dict[str, str] | None:
        """Return HassOS upgrade map."""
        return self._data.get(ATTR_HASSOS_UPGRADE)

    @property
    def version_cli(self) -> AwesomeVersion | None:
        """Return latest version of CLI."""
        return self._data.get(ATTR_CLI)

    @property
    def version_dns(self) -> AwesomeVersion | None:
        """Return latest version of DNS."""
        return self._data.get(ATTR_DNS)

    @property
    def version_audio(self) -> AwesomeVersion | None:
        """Return latest version of Audio."""
        return self._data.get(ATTR_AUDIO)

    @property
    def version_observer(self) -> AwesomeVersion | None:
        """Return latest version of Observer."""
        return self._data.get(ATTR_OBSERVER)

    @property
    def version_multicast(self) -> AwesomeVersion | None:
        """Return latest version of Multicast."""
        return self._data.get(ATTR_MULTICAST)

    @property
    def image_homeassistant(self) -> str | None:
        """Return image of Home Assistant docker."""
        if ATTR_HOMEASSISTANT not in self._data[ATTR_IMAGE]:
            return None
        return self._data[ATTR_IMAGE][ATTR_HOMEASSISTANT].format(
            machine=self.sys_machine
        )

    @property
    def image_supervisor(self) -> str | None:
        """Return image of Supervisor docker."""
        if ATTR_SUPERVISOR not in self._data[ATTR_IMAGE]:
            return None
        return self._data[ATTR_IMAGE][ATTR_SUPERVISOR].format(
            arch=self.sys_arch.supervisor
        )

    @property
    def image_cli(self) -> str | None:
        """Return image of CLI docker."""
        if ATTR_CLI not in self._data[ATTR_IMAGE]:
            return None
        return self._data[ATTR_IMAGE][ATTR_CLI].format(arch=self.sys_arch.supervisor)

    @property
    def image_dns(self) -> str | None:
        """Return image of DNS docker."""
        if ATTR_DNS not in self._data[ATTR_IMAGE]:
            return None
        return self._data[ATTR_IMAGE][ATTR_DNS].format(arch=self.sys_arch.supervisor)

    @property
    def image_audio(self) -> str | None:
        """Return image of Audio docker."""
        if ATTR_AUDIO not in self._data[ATTR_IMAGE]:
            return None
        return self._data[ATTR_IMAGE][ATTR_AUDIO].format(arch=self.sys_arch.supervisor)

    @property
    def image_observer(self) -> str | None:
        """Return image of Observer docker."""
        if ATTR_OBSERVER not in self._data[ATTR_IMAGE]:
            return None
        return self._data[ATTR_IMAGE][ATTR_OBSERVER].format(
            arch=self.sys_arch.supervisor
        )

    @property
    def image_multicast(self) -> str | None:
        """Return image of Multicast docker."""
        if ATTR_MULTICAST not in self._data[ATTR_IMAGE]:
            return None
        return self._data[ATTR_IMAGE][ATTR_MULTICAST].format(
            arch=self.sys_arch.supervisor
        )

    @property
    def ota_url(self) -> str | None:
        """Return OTA url for OS."""
        return self._data.get(ATTR_OTA)

    @property
    def channel(self) -> UpdateChannel:
        """Return upstream channel of Supervisor instance."""
        return self._data[ATTR_CHANNEL]

    @channel.setter
    def channel(self, value: UpdateChannel):
        """Set upstream mode."""
        self._data[ATTR_CHANNEL] = value

    async def _check_connectivity(self, connectivity: bool):
        """Fetch data once connectivity is true."""
        if connectivity:
            await self.reload()

    @Job(
        name="updater_fetch_data",
        conditions=[
            JobCondition.ARCHITECTURE_SUPPORTED,
            JobCondition.INTERNET_SYSTEM,
            JobCondition.HOME_ASSISTANT_CORE_SUPPORTED,
            JobCondition.OS_SUPPORTED,
        ],
        on_condition=UpdaterJobError,
        throttle_period=timedelta(seconds=30),
        concurrency=JobConcurrency.REJECT,
        throttle=JobThrottle.THROTTLE,
        detach=True,
    )
    async def fetch_data(self):
        """Fetch current versions from Github.

        Is a coroutine.
        """
        url = URL_HASSIO_VERSION.format(channel=self.channel)
        machine = self.sys_machine or "default"

        # Get data
        try:
            _LOGGER.info("Fetching update data from %s", url)
            timeout = aiohttp.ClientTimeout(total=10)
            async with self.sys_websession.get(url, timeout=timeout) as request:
                if request.status != 200:
                    raise UpdaterError(
                        f"Fetching version from {url} response with {request.status}",
                        _LOGGER.warning,
                    )
                data = await request.read()

        except (aiohttp.ClientError, TimeoutError) as err:
            # Nudge a fresh connectivity check; the probe is authoritative,
            # this error path only hints that something may be wrong.
            self.sys_supervisor.request_connectivity_check()
            raise UpdaterError(
                f"Can't fetch versions from {url}: {str(err) or 'Timeout'}",
                _LOGGER.warning,
            ) from err

        # Fetch was successful. If there's a connectivity listener, time to remove it
        if self._connectivity_listener:
            self.sys_bus.remove_listener(self._connectivity_listener)
            self._connectivity_listener = None

        # Parse data
        try:
            data = json.loads(data)
        except json.JSONDecodeError as err:
            raise UpdaterError(
                f"Can't parse versions from {url}: {err}", _LOGGER.warning
            ) from err

        # data valid?
        if not data or data.get(ATTR_CHANNEL) != self.channel:
            raise UpdaterError(f"Invalid data from {url}", _LOGGER.warning)

        events = ["supervisor", "core"]
        # Collect into local dicts so a missing key leaves _data untouched
        versions: dict[str, Any] = {}
        images: dict[str, Any] = {}
        try:
            # Update supervisor version
            versions[ATTR_SUPERVISOR] = AwesomeVersion(data["supervisor"])

            # Update Home Assistant core version
            versions[ATTR_HOMEASSISTANT] = AwesomeVersion(
                data["homeassistant"][machine]
            )

            # Update HassOS version
            if self.sys_os.board:
                versions[ATTR_OTA] = data["ota"]
                if version := data["hassos"].get(self.sys_os.board):
                    versions[ATTR_HASSOS_UNRESTRICTED] = AwesomeVersion(version)
                    # Store the upgrade map for persistent access
                    versions[ATTR_HASSOS_UPGRADE] = data.get("hassos-upgrade", {})
                    events.append("os")
                else:
                    _LOGGER.warning(
                        "Board '%s' not found in version file. No OS updates.",
                        self.sys_os.board,
                    )

            # Update Home Assistant plugins
            versions[ATTR_CLI] = AwesomeVersion(data["cli"])
            versions[ATTR_DNS] = AwesomeVersion(data["dns"])
            versions[ATTR_AUDIO] = AwesomeVersion(data["audio"])
            versions[ATTR_OBSERVER] = AwesomeVersion(data["observer"])
            versions[ATTR_MULTICAST] = AwesomeVersion(data["multicast"])

            # Update images for that versions
            images[ATTR_HOMEASSISTANT] = data["images"]["core"]
            images[ATTR_SUPERVISOR] = data["images"]["supervisor"]
            images[ATTR_AUDIO] = data["images"]["audio"]
            images[ATTR_CLI] = data["images"]["cli"]
            images[ATTR_DNS] = data["images"]["dns"]
            images[ATTR_OBSERVER] = data["images"]["observer"]
            images[ATTR_MULTICAST] = data["images"]["multicast"]

        except KeyError as err:
            raise UpdaterError(
                f"Can't process version data: {err}", _LOGGER.warning
            ) from err

        self._data.update(versions)
        self._data[ATTR_IMAGE].update(images)

        await self.save_data()

        # Send status update to core
        for event in events:
            self.sys_homeassistant.websocket.supervisor_update_event(event)
''',
    "supervisor/api/os.py": '''class APIOS:
    @property
    def _core_handles_version_pending(self) -> bool:
        """Return True if the installed Core consumes version_pending."""
        return (
            self.sys_homeassistant.version is not None
            and self.sys_homeassistant.version != LANDINGPAGE
            and version_is_new_enough(
                self.sys_homeassistant.version, CORE_VERSION_PENDING_MIN_VERSION
            )
        )

    @api_process
    async def info(self, request: web.Request) -> dict[str, Any]:
        """Return OS information."""
        return {
            # For Core versions unaware of version_pending, report an installed
            # update pending activation as the current version: the Core update
            # entity compares version with version_latest, so it would offer
            # the update again otherwise.
            ATTR_VERSION: self.sys_os.version
            if self._core_handles_version_pending
            else self.sys_os.version_pending or self.sys_os.version,
            ATTR_VERSION_LATEST: self.sys_os.latest_version,
            ATTR_VERSION_PENDING: self.sys_os.version_pending,
            ATTR_UPDATE_AVAILABLE: self.sys_os.need_update,
            ATTR_BOARD: self.sys_os.board,
            ATTR_BOOT: self.sys_dbus.rauc.boot_slot,
            ATTR_DATA_DISK: self.sys_os.datadisk.disk_used_id,
            ATTR_BOOT_SLOTS: {
                slot.bootname: {
                    ATTR_STATE: slot.state,
                    ATTR_STATUS: slot.boot_status,
                    ATTR_VERSION: slot.bundle_version,
                }
                for slot in self.sys_os.slots
                if slot.bootname
            },
        }

    @api_process
    async def update(self, request: web.Request) -> None:
        """Update OS."""
        body = await api_validate(SCHEMA_VERSION, request)
        version = body.get(ATTR_VERSION, self.sys_os.latest_version)

        await asyncio.shield(self.sys_os.update(version))
''',
}

# Hash complete source segments with decorators for offline integrity checks.
SHA256 = {
    "supervisor/os/manager.py": "070ed4809e8e4091cfa30ce101d71a5ce9e40720665d15707f157c7ba77b513d",
    "supervisor/updater.py": "ec7ec949548a7c22a283094962c98699a56b336d7e19740ed9461707b2011a2d",
    "supervisor/api/os.py": "593ff774fcd102dac42999d1be075add7592d7242876247a3dd5e1ba445de4f5",
}
