# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import json

# Third-party imports.
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_SCHEDULER_SHUTDOWN
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import STATE_PAUSED, STATE_RUNNING, STATE_STOPPED
from apscheduler.triggers.interval import IntervalTrigger

# Enthought library imports.
from traits.api import (
    Bool,
    Event,
    HasTraits,
    Instance,
    Int,
    List,
    Str,
    observe,
    provides,
)

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.hardware_device_monitoring_helpers import (
    ClaimedPort,
    check_devices_available,
    claim_port_by_device_id,
)

# Local imports.
from ..interfaces.i_peripheral_device_control_mixin_service import (
    IPeripheralDeviceControlMixinService,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# silence all APScheduler job-exception logs
get_logger("apscheduler.executors.default").setLevel(level="WARNING")


@provides(IPeripheralDeviceControlMixinService)
class PeripheralDeviceMonitorMixinService(HasTraits):
    """Generic mixin that monitors for a serial peripheral by HWID, connects to
    it when found, and maintains/resumes that connection.

    Subclasses customize the device by overriding:
        ``_default_hwids`` — HWIDs to scan for when no payload is supplied.
        ``_make_proxy(port_name)`` — build and return the device's serial proxy.
        ``_device_id_fragment`` — set when the device shares its VID:PID with
            other peripherals (e.g. the Pico-based boards): each candidate
            port is then probed for a whoami ``device_id`` containing this
            fragment before it is claimed.
        ``_find_port(hwids)`` — locate the serial port (defaults to a
            device-id probe when ``_device_id_fragment`` is set, else a
            USB-serial HWID grep); override when the device's port discovery
            differs entirely.
    """

    id = Str("peripheral_device_monitor_mixin_service")
    name = Str("Peripheral Device Monitor Mixin")
    monitor_scheduler = Instance(
        BackgroundScheduler,
        desc="An AP scheduler job to periodically look for connected ports.",
    )

    _default_hwids = List(Str)
    _device_id_fragment = Str(
        desc="whoami device_id substring identifying this device's boards; "
        "empty disables identity probing"
    )
    _unidentified_fallback_scans = Int(
        3,
        desc="consecutive scans a port must stay unidentified before the "
        "older-firmware fallback may claim it",
    )
    # Track if we've shown the error for current disconnection
    _error_shown = Bool(False)
    _searching = Event(desc="Is the monitor thread actively scanning right now?")

    @observe("_searching")
    def _searching_changed(self, event):
        logger.info(
            f"{self._device_name} connections monitoring thread "
            f"{'active' if event.new else 'inactive'}."
        )
        publish_message(message=json.dumps(event.new), topic=self.searching_topic)

    # ---- device-specific hooks (override in subclasses) ---------------------

    def _make_proxy(self, port_name):
        """Build and return the device serial proxy connected on ``port_name``."""
        raise NotImplementedError

    def _find_port(self, hwids):
        """Return the serial port for a device matching one of ``hwids``.
        With ``_device_id_fragment`` set, candidates are disambiguated by
        their whoami identity (needed when several peripherals share one
        VID:PID) and returned as a ClaimedPort whose handle has stayed open
        since the identifying probe — _make_proxy hands it to the proxy so
        the port is never up for grabs between identification and
        connection."""
        if self._device_id_fragment:
            return claim_port_by_device_id(
                hwids,
                self._device_id_fragment,
                min_unidentified_scans=self._unidentified_fallback_scans,
            )
        return check_devices_available(hwids)

    ######################## Methods to Expose #########################

    def on_start_device_monitoring_request(
        self, timestamped_message: "TimestampedMessage"
    ):
        """Start looking for devices connected using their hwids. If the device is
        already connected, publishes the connected signal. The message may be a
        JSON-serialized list of hwids to check; otherwise ``_default_hwids`` is used.
        """
        if timestamped_message.content:
            hwids_to_check = json.loads(timestamped_message.content)
        else:
            hwids_to_check = list(self._default_hwids)

        # if device already connected, exit after publishing connection
        if self.connection_active:
            publish_message(f"{self._device_name}_connected", self.connected_topic)
            self._searching = False
            return None

        ## A live (running or paused) monitor is reused as-is. A shut-down one
        ## CANNOT be restarted: APScheduler's start() returns and flips the
        ## state to RUNNING, but the scan job never fires again (its executor
        ## and jobstore were torn down by shutdown()). That happens after
        ## cleanup() releases the port for a firmware upload — so a stopped
        ## scheduler is rebuilt from scratch below instead of restarted, else
        ## the device would never be rediscovered and stay disconnected.
        scheduler = self.monitor_scheduler
        if (
            isinstance(scheduler, BackgroundScheduler)
            and scheduler.state != STATE_STOPPED
        ):
            if scheduler.state == STATE_RUNNING:
                logger.warning(
                    f"{self._device_name} connections are already being monitored."
                )
            elif scheduler.state == STATE_PAUSED:
                scheduler.resume()
                logger.info(
                    f"{self._device_name} connection monitoring was paused, "
                    "now it is resumed."
                )
            else:
                logger.error(
                    f"Invalid {self._device_name} monitor scheduler state: "
                    f"it is {scheduler.state}"
                )
            self._searching = True
            return None

        ## No monitor yet, or the previous one was shut down: build a fresh one.
        self._create_and_start_monitor(hwids_to_check)
        self._searching = True

    def _create_and_start_monitor(self, hwids_to_check):
        """Build and start a fresh port-scanning scheduler."""

        def check_devices_with_error_handling():
            """Wrapper to handle errors from the port finder."""
            try:
                return self._find_port(hwids_to_check)
            except Exception as e:
                if not self._error_shown:
                    logger.error(f"{str(e)}")
                    self._error_shown = True
                return None

        scheduler = BackgroundScheduler()
        scheduler.add_job(
            func=check_devices_with_error_handling,
            trigger=IntervalTrigger(seconds=2),
        )
        scheduler.add_listener(self._on_port_found, EVENT_JOB_EXECUTED)
        scheduler.add_listener(self._on_monitor_shutdown, EVENT_SCHEDULER_SHUTDOWN)
        self.monitor_scheduler = scheduler

        logger.info(f"{self._device_name} monitor created and started")
        scheduler.start()

    def on_retry_connection_request(self, message):
        if self.connection_active:
            logger.info(
                f"Retry connection request rejected: {self._device_name} "
                "already connected"
            )
            return
        # A shutdown (or never-started) monitor stays down: cleanup() stops it
        # deliberately — e.g. a firmware upload releasing the port — and the
        # disconnect-triggered retry must not resurrect the search; only a new
        # start_device_monitoring request restarts it.
        scheduler = self.monitor_scheduler
        if (
            not isinstance(scheduler, BackgroundScheduler)
            or scheduler.state == STATE_STOPPED
        ):
            logger.info(
                f"{self._device_name} monitoring is stopped; not resuming the search."
            )
            return
        logger.info(f"Attempting to retry connecting with a {self._device_name}")
        scheduler.resume()
        self._searching = True

    ############################################################
    # Connect / Disconnect signal handlers
    ############################################################

    def on_disconnected_signal(self, message):
        # set connection inactive in case it was not changed.
        if self.connection_active:
            self.connection_active = False

        # Terminate the proxy and reset it to None to allow a new connection.
        if self.proxy is not None:
            try:
                self.proxy.terminate()
                logger.info(f" {self._device_name} Proxy terminated")
            except Exception as e:
                logger.debug(
                    f"Error terminating {self._device_name} proxy on disconnect: {e}"
                )
            self.proxy = None

        logger.info(
            f" {self._device_name} disconnected. "
            f"Resuming search for {self._device_name} connection."
        )
        self.on_retry_connection_request(message="")

    def on_connected_signal(self, message):
        # set connection active in case it was not changed.
        if not self.connection_active:
            self.connection_active = True

        # Connected → the scan is over (the monitor pauses on a found port).
        self._searching = False

    def cleanup(self):
        """Stop the monitor thread (which announces the search has stopped via the
        shutdown listener) before the base cleanup terminates the proxy. Lets a
        frontend in another process re-enable its search control when this backend
        shuts down."""
        scheduler = self.monitor_scheduler
        if (
            isinstance(scheduler, BackgroundScheduler)
            and scheduler.state != STATE_STOPPED
        ):
            try:
                scheduler.shutdown(wait=False)
            except Exception as e:
                logger.debug(f"Error stopping {self._device_name} monitor: {e}")
        super().cleanup()

    ######################## Protected methods #########################
    def _on_monitor_shutdown(self, event=None):
        """The monitor thread stopped — announce that the search is no longer
        running (mirrors the start flip) so a frontend re-enables its
        'search connection' control. A hard process kill can't reach here.

        _searching is an Event trait (write-only, notifies on every write),
        so announce unconditionally — the frontend's searching flag is
        idempotent."""
        self._searching = False

    def _on_port_found(self, event):
        """What to do when the device has been found on a port."""
        # if the port finder returned nothing => still disconnected
        if not event.retval:
            return

        logger.debug(f"{self._device_name} port found")
        self.monitor_scheduler.pause()
        logger.debug(f"Paused {self._device_name} monitor")
        self.port_name = str(event.retval)
        logger.info(
            f"Attempting to connect to {self._device_name} on port: {self.port_name}"
        )
        # Pass the finder's retval itself: a ClaimedPort carries the serial
        # handle held open since the identifying probe, which _make_proxy
        # hands to the proxy.
        self._connect_to_device(port_name=event.retval)
        self._error_shown = False  # Reset error state when device is found

    def _connect_to_device(self, port_name):
        """Once a port is found, attempt to connect to the device on that port.
        If already connected, do nothing.
        """
        if self.proxy is None:
            logger.debug(f"{self._device_name} not connected. Attempting to connect")
            try:
                logger.debug(
                    f"Attempting to create {self._device_name} serial proxy "
                    f"on port {port_name}"
                )
                self.proxy = self._make_proxy(port_name)
                logger.info(f"{self._device_name} connected on port {port_name}")

                # once setup, run on connected routine in case it did not get triggered
                if not self.connection_active:
                    self.on_connected_signal("")

            except Exception as e:
                logger.error(
                    f"An unexpected error occurred with {self._device_name}: {e}",
                    exc_info=True,
                )
                # Don't leak the claimed handle: release the port so the
                # next scan (or the rightful monitor) can reach it.
                if isinstance(port_name, ClaimedPort):
                    port_name.close()

            finally:
                # If the connection is not active, the 'try' block failed:
                # run disconnect routine.
                if not self.connection_active:
                    self.on_disconnected_signal("")

        else:
            logger.info(
                f"{self._device_name.title()} already connected on port {port_name}"
            )
