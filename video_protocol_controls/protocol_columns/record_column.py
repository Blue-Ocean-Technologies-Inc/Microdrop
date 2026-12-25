# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Record column — Bool checkbox; bracketing semantics: publish a JSON start
payload to DEVICE_VIEWER_SCREEN_RECORDING on flip-on, publish a stop payload on
flip-off.  Cross-step state is tracked via ctx.protocol.scratch so
change-detection survives across multiple steps of the same protocol run.

Bracketing semantics in detail:
  - flip-on  (False --> True):  publish {"action": "start", "directory": ...,
                                         "step_description": ..., "step_id": ...,
                                         "show_status_message": false}
  - flip-off (True → False):  publish {"action": "stop"}
  - on_protocol_end:           if recording was left active, publish {"action": "stop"}
                                and reset scratch — ensures the consumer is never
                                left in a recording state after the run finishes.

⚠ The key is "directory" (NOT "experiment_dir") — the device_viewer consumer
expects this key; do not change it.

Convention for cross-step scratch keys in this plugin: dot-namespaced as
'video_protocol_controls.<state_var>' so Tasks 3 (Video) and 5 (Capture)
can add their own keys without colliding with each other or with any other
plugin's scratch entries (e.g. routes_column's DURATION_CONSUMED_KEY).
"""

# Standard library imports.
import json

# Enthought library imports.
from traits.api import Bool

# Microdrop package imports.
from device_viewer.consts import (
    DEVICE_VIEWER_RECORDING_ACTIVE_KEY,
    DEVICE_VIEWER_SCREEN_RECORDING,
)
from microdrop_application.dialogs.pyface_wrapper import YES, confirm
from microdrop_application.helpers import get_microdrop_redis_globals_manager
from pluggable_protocol_tree.models.column import (
    BaseColumnHandler,
    BaseColumnModel,
    Column,
)
from pluggable_protocol_tree.views.columns.checkbox import CheckboxColumnView
from video_protocol_controls.consts import EXPERIMENT_DIR_SCRATCH_KEY

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

app_globals = get_microdrop_redis_globals_manager()

RECORDING_ACTIVE_KEY = "video_protocol_controls.record_active"


class RecordColumnModel(BaseColumnModel):
    """Per-step record flag stored as a Bool on each row."""

    def trait_for_row(self):
        return Bool(bool(self.default_value), desc="Record video during step")


class RecordHandler(BaseColumnHandler):
    """Publishes screen-recording start/stop only when the value flips.

    Priority 10 — runs in the earliest bucket so recording starts before
    V/F (priority 20) or RoutesHandler (priority 30).  Fire-and-forget —
    DEVICE_VIEWER_SCREEN_RECORDING has no ack topic; the legacy code in
    protocol_grid/services/utils.py is also fire-and-forget.

    Cross-step state is held in ctx.protocol.scratch[RECORDING_ACTIVE_KEY]
    so the change-detection survives across multiple steps of the same
    protocol run, and is reset cleanly between runs (scratch is per-run).
    A preview publishes nothing and leaves that state unset, so its end hook
    never stops a recording the user started.

    Note on hook ordering at protocol end: this handler shares priority 10
    with VideoHandler, which means their on_protocol_end hooks run in
    parallel inside the executor's thread pool (executor.py groups same-
    priority columns into one bucket). That race is benign here because
    the two cleanups publish to independent topics
    (DEVICE_VIEWER_SCREEN_RECORDING vs DEVICE_VIEWER_CAMERA_ACTIVE) — if
    a future hook at this priority needs to run before or after recording
    stops, give it a different priority rather than relying on dict order.
    """

    priority = 10
    # No wait_for_topics — fire-and-forget; list stays empty (inherited default).

    def _check_video_recording_and_show_status_message(self) -> bool:
        """Check if video recording is active and show warning dialog.

        Returns True if protocol should proceed, False to cancel.
        """
        if not app_globals.get(DEVICE_VIEWER_RECORDING_ACTIVE_KEY, False):
            return True

        result = confirm(
            None,
            "A video recording session is currently active.",
            title="Video Recording In Progress",
            informative="Starting the protocol will terminate the current recording "
            "session and new sessions will be created as dictated by the protocol "
            "steps.<br><br>Do you want to continue?",
            yes_label="Continue",
            no_label="Cancel",
        )
        if result == YES:
            message_data = {"action": "stop"}
            publish_message(
                topic=DEVICE_VIEWER_SCREEN_RECORDING, message=json.dumps(message_data)
            )
            return True
        return False

    def on_pre_protocol_start(self, ctx):
        """Once per run, before realtime-mode activation and logging start
        (priority 10 — the earliest pre-protocol bucket). If a recording is
        active and the operator cancels, stop the run here so the
        lower-priority realtime/logging hooks never fire. A preview records
        nothing, so it leaves the user's recording running and does not ask.
        """
        if getattr(ctx, "preview_mode", False):
            return

        proceed = ctx.prompt_gui(self._check_video_recording_and_show_status_message)

        if not proceed:
            ctx.stop_event.set()

    def on_pre_step(self, row, ctx):
        """Publish recording start/stop only when the record flag flips.

        `ctx` here is a StepContext; protocol-scoped scratch is accessed via
        `ctx.protocol.scratch`.
        """
        if getattr(ctx.protocol, "preview_mode", False):
            return

        desired = bool(row.record)
        last = bool(ctx.protocol.scratch.get(RECORDING_ACTIVE_KEY, False))
        if desired == last:
            return

        if desired and not last:
            # Flip-on: send the start payload with step metadata + experiment dir.
            payload = {
                "action": "start",
                "directory": ctx.protocol.scratch.get(EXPERIMENT_DIR_SCRATCH_KEY, ""),
                "step_description": row.name,
                "step_id": row.dotted_path(),
                "show_status_message": False,
            }
            publish_message(
                topic=DEVICE_VIEWER_SCREEN_RECORDING,
                message=json.dumps(payload),
            )
        else:
            # Flip-off: send the stop payload.
            publish_message(
                topic=DEVICE_VIEWER_SCREEN_RECORDING,
                message=json.dumps({"action": "stop"}),
            )

        ctx.protocol.scratch[RECORDING_ACTIVE_KEY] = desired

    def on_protocol_end(self, ctx):
        """Stop recording if the protocol ended with recording still active.

        `ctx` here is a ProtocolContext; scratch is accessed directly via
        `ctx.scratch` (not `ctx.protocol.scratch`).
        """
        if ctx.scratch.get(RECORDING_ACTIVE_KEY, False):
            publish_message(
                topic=DEVICE_VIEWER_SCREEN_RECORDING,
                message=json.dumps({"action": "stop"}),
            )
            ctx.scratch[RECORDING_ACTIVE_KEY] = False


def make_record_column():
    """Return a fresh Record column instance (model + checkbox view + handler)."""
    return Column(
        model=RecordColumnModel(
            col_id="record",
            col_name="Record",
            default_value=False,
        ),
        view=CheckboxColumnView(),
        handler=RecordHandler(),
    )
