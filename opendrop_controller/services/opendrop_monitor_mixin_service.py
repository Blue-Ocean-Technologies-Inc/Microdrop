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
import time
from threading import Lock

# Third-party imports.
from apscheduler.events import EVENT_JOB_EXECUTED
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import STATE_PAUSED, STATE_RUNNING, STATE_STOPPED
from apscheduler.triggers.interval import IntervalTrigger

# Enthought library imports.
from traits.api import Any, Bool, HasTraits, Instance, Str, provides

# Local imports.
from ..consts import BOARD_BOOT_TIMEOUT_S, BOARD_PROBE_INTERVAL_S
from ..interfaces.i_opendrop_control_mixin_service import IOpenDropControlMixinService
from ..opendrop_serial_proxy import OpenDropSerialProxy
from ..port_discovery import find_opendrop_port

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


@provides(IOpenDropControlMixinService)
class OpenDropMonitorMixinService(HasTraits):
    id = Str("opendrop_monitor_mixin_service")
    name = Str("OpenDrop Monitor Mixin")
    monitor_scheduler = Instance(
        BackgroundScheduler,
        desc="APScheduler job that periodically scans serial ports for OpenDrop.",
    )
    #: True once a failed attempt is logged, until the next connection.
    _error_shown = Bool(False)
    #: True while an attempt runs: it can outlast the monitor interval.
    _connecting = Bool(False)
    #: True once cleanup has run: nothing may connect any more.
    _stopped = Bool(False)
    #: Makes accepting a connection and stopping exclude each other.
    #: ``Instance(Lock)`` is rejected on the Pi's Python 3.12.
    stop_lock = Any()
    opendrop_connection_active = Bool(False)

    def _stop_lock_default(self):
        return Lock()

    def cleanup(self):
        """Stop monitoring for good and close the connection.

        An attempt still waiting for its board gives up and closes its own
        port.
        """
        with self.stop_lock:
            self._stopped = True

        if self.monitor_scheduler is not None and self.monitor_scheduler.running:
            self.monitor_scheduler.shutdown(wait=False)

        super().cleanup()

    def on_start_device_monitoring_request(self, *args, **kwargs):
        if self._stopped:
            logger.info("OpenDrop monitoring not started: the plugin stopped.")
            return

        if self.opendrop_connection_active and self.proxy is not None:
            self._publish_connected()
            return

        if hasattr(self, "monitor_scheduler") and isinstance(
            self.monitor_scheduler, BackgroundScheduler
        ):
            if self.monitor_scheduler.state == STATE_RUNNING:
                logger.info("OpenDrop monitoring already running.")
                return
            if self.monitor_scheduler.state == STATE_STOPPED:
                self.monitor_scheduler.start()
                logger.info("OpenDrop monitoring restarted.")
                return
            if self.monitor_scheduler.state == STATE_PAUSED:
                self.monitor_scheduler.resume()
                logger.info("OpenDrop monitoring resumed.")
                return

        scheduler = BackgroundScheduler()
        scheduler.add_job(
            func=self._monitor_connection,
            trigger=IntervalTrigger(seconds=2),
        )
        scheduler.add_listener(self._on_port_discovered, EVENT_JOB_EXECUTED)
        self.monitor_scheduler = scheduler
        self.monitor_scheduler.start()
        logger.info("OpenDrop monitor started.")

    def on_retry_connection_request(self, message):
        if self.opendrop_connection_active:
            logger.info("Retry ignored: OpenDrop already connected.")
            return
        if (
            self.monitor_scheduler is not None
            and self.monitor_scheduler.state == STATE_PAUSED
        ):
            self.monitor_scheduler.resume()
            logger.info("Retry requested. Resumed OpenDrop monitor.")
            return
        self.on_start_device_monitoring_request(message)

    def _monitor_connection(self):
        """
        Run every 2s: if connected, verify serial is still valid; if not, try to
        discover and connect.
        Returns list of port candidates for _on_port_discovered (empty when
        connected and ok).
        """
        if self.opendrop_connection_active and self.proxy is not None:
            if not self.proxy.check_connection():
                logger.warning("OpenDrop connection check failed (device gone).")
                self.on_disconnected_signal("")
            return []
        return self._discover_port()

    def _discover_port(self):
        # Use explicit port hint if set, else find by OpenDrop VID:PID
        # (e.g. Feather M0).
        port_hint = str(self.preferences.port_hint or "").strip()
        port = find_opendrop_port(port_hint=port_hint if port_hint else None)
        if port:
            return [port]
        return []

    def _on_port_discovered(self, event):
        if self._stopped or self.opendrop_connection_active or self._connecting:
            return

        self._connecting = True

        try:
            candidates = event.retval or []

            for port_name in candidates:
                if self._attempt_connect(port_name):
                    return

        finally:
            self._connecting = False

    def _attempt_connect(self, port_name: str) -> bool:
        """Connect to the board on ``port_name``; True once it has answered.

        A failed attempt publishes nothing, since nothing was connected, and is
        logged only the first time: the monitor retries every 2 s.
        """
        proxy = None

        try:
            proxy = OpenDropSerialProxy(
                port=port_name,
                baud_rate=int(self.preferences.baud_rate),
                serial_timeout_s=float(self.preferences.serial_timeout_s),
            )
            proxy.connect()
            telemetry = self._wait_for_board(proxy)

            with self.stop_lock:
                if self._stopped:
                    raise RuntimeError("the plugin stopped")

                self.proxy = proxy
                self.opendrop_connection_active = True
                telemetry["feedback_mask"] = proxy.state_of_channels
                self._publish_telemetry(telemetry)
                self._publish_connected()

            logger.info(f"Connected to OpenDrop on {port_name}")
            self._error_shown = False
            return True
        except Exception as exc:
            if proxy is not None:
                proxy.close()
            self.proxy = None
            self.opendrop_connection_active = False
            if not self._error_shown:
                logger.warning(f"Could not connect to OpenDrop on {port_name}: {exc}")
                self._error_shown = True
            return False

    def _wait_for_board(self, proxy):
        """Write the state until the board answers; return its telemetry."""
        deadline = time.monotonic() + BOARD_BOOT_TIMEOUT_S

        while not self._stopped:
            remaining_s = deadline - time.monotonic()

            if remaining_s <= 0:
                raise TimeoutError("the board did not answer")

            telemetry = self._write_state(proxy, max_wait_s=remaining_s)

            if telemetry.get("connected", False):
                return telemetry

            remaining_s = max(0, deadline - time.monotonic())
            time.sleep(min(BOARD_PROBE_INTERVAL_S, remaining_s))

        raise RuntimeError("the plugin stopped")

    def on_disconnected_signal(self, message):
        """Drop a lost connection. Called where the loss is noticed, never for
        the published signal, which can arrive after a reconnect."""
        # The monitor and a failed write can both notice the same loss.
        was_active = self.opendrop_connection_active
        super().on_disconnected_signal(message)

        if was_active:
            logger.warning("OpenDrop disconnected.")
            self._publish_disconnected()

        if self.monitor_scheduler is not None and not self._stopped:
            if self.monitor_scheduler.state == STATE_PAUSED:
                self.monitor_scheduler.resume()
            elif self.monitor_scheduler.state == STATE_STOPPED:
                self.monitor_scheduler.start()
