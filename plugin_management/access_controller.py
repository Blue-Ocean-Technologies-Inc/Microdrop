# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Frontend Dramatiq subscriber for plugin access status and protocol deferral."""

# Standard library imports.
import uuid

# Third-party imports.
from pydantic import ValidationError

# Enthought library imports.
from pyface.api import GUI
from traits.api import Any, Bool, Callable, HasTraits, Instance, Str

# Microdrop package imports.
from plugin_access_controller.consts import (
    AccessSnapshotRequest,
    AccessStatusMessage,
    CredentialsChangedMessage,
    RefreshAccessRequest,
    credentials_changed_publisher,
    refresh_access_publisher,
    snapshot_access_publisher,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import basic_listener_actor_routine
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE
from microdrop_utils.plugin_access_decisions import ACCESS_CHECK_TIMEOUT_S

# Local imports.
from .access_model import PluginAccessModel

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def parse_protocol_running_flag(raw):
    """Parse the string-boolean ``PROTOCOL_RUNNING`` payload safely.

    ``bool("False")`` is True in Python, so only ``"true"`` (case-insensitive)
    or boolean ``True`` counts as running.
    """
    if isinstance(raw, bool):
        return raw

    return str(raw or "").strip().lower() == "true"


class PluginAccessFrontendController(HasTraits):
    """Receives backend ``plugin_access/signals/status`` updates and
    ``device_viewer.consts.PROTOCOL_RUNNING`` signals, updates the local
    ``ActivationGate`` and ``PluginAccessModel``, and serializes GUI-thread
    group reconciliation through ``PluginJobRunner``."""

    #: Display name used by ``basic_listener_actor_routine`` logs.
    name = Str("PluginAccessFrontendController")

    #: This process's session listener queue.
    origin = Str(SESSION_LISTENER_QUEUE)

    #: Frontend access status model.
    model = Instance(PluginAccessModel, ())

    #: Shared local ActivationGate updated immediately on each snapshot.
    access_gate = Any(None)

    #: PluginJobRunner used to serialize GUI-thread reconciliation.
    job_runner = Any(None)

    #: Injectable GUI-thread dispatcher (defaults to ``GUI.invoke_later``).
    dispatch = Callable(GUI.invoke_later)

    #: Injectable delayed dispatcher ``(milliseconds, callable)``.
    dispatch_after = Callable(GUI.invoke_after)

    #: Optional callback ``(event_kind, payload) -> None`` for UI cards.
    on_access_notice = Callable(None)

    #: Injectable publishers for pure unit tests.
    publish_refresh = Callable(refresh_access_publisher.publish)
    publish_snapshot = Callable(snapshot_access_publisher.publish)
    publish_credentials_changed = Callable(credentials_changed_publisher.publish)

    #: Tracks whether the initial startup snapshot has been reconciled.
    _startup_reconciled = Bool(False)

    #: Tracks the last host for which explicit sign-out was announced.
    _last_signed_out_host = Str()

    #: Previous set of locked group names (to detect lock/unlock transitions).
    _previous_locked = Any()

    def __init__(self, **traits):
        super().__init__(**traits)
        self._previous_locked = set()

    def handle_message(self, timestamped_message, topic):
        """Dispatch incoming Dramatiq messages to ``_on_<topic>_triggered``."""
        basic_listener_actor_routine(self, timestamped_message, topic)

    def _on_status_triggered(self, timestamped_message):
        try:
            msg = AccessStatusMessage.model_validate_json(timestamped_message.content)

        except ValidationError as error:
            logger.warning(f"ignoring invalid plugin access status: {error}")

            return

        if msg.environment_id != self.model.environment_id:
            return

        self.dispatch(self._apply_status_on_gui, msg)

    def _on_protocol_running_triggered(self, timestamped_message):
        running = parse_protocol_running_flag(timestamped_message.content)
        self.dispatch(self._set_protocol_running_on_gui, running)

    def _apply_status_on_gui(self, msg):
        prev_states = {
            url: (status.visibility, status.eligibility, status.lock_kind)
            for url, status in self.model.channels.items()
        }

        if self.access_gate is not None:
            self.access_gate.apply_snapshot(msg)

        if not self.model.apply_snapshot(msg):
            return

        new_states = {
            url: (status.visibility, status.eligibility, status.lock_kind)
            for url, status in self.model.channels.items()
        }
        needs_startup = (
            not self._startup_reconciled and self.model.initial_probe_complete
        )

        if new_states == prev_states and not needs_startup:
            return

        if self.job_runner is None:
            return

        self.job_runner.submit_access_reconcile(
            defer_unload=lambda: self.model.protocol_running,
            on_complete=self._after_reconcile,
        )

    def _set_protocol_running_on_gui(self, running):
        was_running = self.model.protocol_running
        self.model.protocol_running = running

        if was_running and not running and self.model.deferred_unload_groups:
            if self.job_runner is not None:
                self.job_runner.submit_access_reconcile(
                    defer_unload=lambda: self.model.protocol_running,
                    on_complete=self._after_reconcile,
                )

    def _after_reconcile(self, summary):
        locked = set(summary.get("locked") or ())
        unloaded = list(summary.get("unloaded") or ())
        deferred = list(summary.get("deferred_unload") or ())
        loaded = list(summary.get("loaded") or ())

        self.model.deferred_unload_groups = deferred

        if not self._startup_reconciled:
            self._previous_locked = locked

            if not self.model.initial_probe_complete:
                return

            self._startup_reconciled = True

            if locked and self.on_access_notice is not None:
                self.on_access_notice(
                    "startup_locked",
                    {"locked_count": len(locked), "locked": sorted(locked)},
                )

            return

        newly_unlocked = self._previous_locked - locked
        self._previous_locked = locked

        if self.on_access_notice is None:
            return

        if deferred:
            self.on_access_notice(
                "deferred",
                {"deferred_count": len(deferred), "deferred": deferred},
            )

        if unloaded:
            self.on_access_notice(
                "locked",
                {
                    "locked_count": len(unloaded),
                    "host": self._last_signed_out_host,
                },
            )
            self._last_signed_out_host = ""

        if newly_unlocked:
            self.on_access_notice(
                "unlocked",
                {
                    "unlocked_count": len(newly_unlocked),
                    "enabled_count": len(loaded),
                },
            )

    def _start_answer_timeout(self, channels=None):
        """Note a status request on the gate and re-evaluate locks once it may
        have gone unanswered, so rows stuck checking access say so."""
        if self.access_gate is None:
            return

        self.access_gate.note_access_requested(channels)
        self.dispatch_after(
            (ACCESS_CHECK_TIMEOUT_S + 1) * 1000, self._on_answer_timeout
        )

    def _on_answer_timeout(self):
        if self.job_runner is None:
            return

        self.job_runner.submit_access_reconcile(
            defer_unload=lambda: self.model.protocol_running,
            on_complete=self._after_reconcile,
        )

    def request_snapshot(self):
        """Ask the backend to republish its latest sanitized status snapshot."""
        self._start_answer_timeout()
        req = AccessSnapshotRequest(
            environment_id=self.model.environment_id,
            origin=self.origin,
            request_id=uuid.uuid4().hex,
        )

        try:
            self.publish_snapshot(req.model_dump(mode="json"))

        except Exception as error:
            logger.debug(f"could not request plugin access snapshot: {error}")

    def request_refresh(self, channels=None, *, force=False):
        """Ask the backend to re-probe locally discovered channels."""
        self._start_answer_timeout(channels)
        req = RefreshAccessRequest(
            environment_id=self.model.environment_id,
            origin=self.origin,
            request_id=uuid.uuid4().hex,
            channels=list(channels or ()),
            force=bool(force),
        )

        try:
            self.publish_refresh(req.model_dump(mode="json"))

        except Exception as error:
            logger.debug(f"could not request plugin access refresh: {error}")

    def announce_credentials_changed(self, host, *, signed_out):
        """Publish a sanitized ``credentials_changed`` signal for ``host``.

        Never carries tokens, fingerprints, or subprocess output.
        """
        clean_host = (host or "").strip().lower()

        if not clean_host:
            return

        if signed_out:
            self._last_signed_out_host = clean_host

        generation = self.model.next_host_generation(clean_host)
        msg = CredentialsChangedMessage(
            environment_id=self.model.environment_id,
            origin=self.origin,
            host=clean_host,
            generation=generation,
            signed_out=bool(signed_out),
        )

        try:
            self.publish_credentials_changed(msg.model_dump(mode="json"))

        except Exception as error:
            logger.warning(f"could not publish credentials_changed: {error}")
