# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Video column — Bool checkbox; on flip-on publish DEVICE_VIEWER_CAMERA_ACTIVE
'true', on flip-off publish 'false'. Cross-step state via ctx.protocol.scratch.
Fire-and-forget — the camera widget has no ack topic for this state change.

Convention for cross-step scratch keys in this plugin: dot-namespaced as
'video_protocol_controls.<state_var>' so Tasks 4 (Record) and 5 (Capture)
can add their own keys without colliding with each other or with any other
plugin's scratch entries (e.g. routes_column's DURATION_CONSUMED_KEY).
"""

# Enthought library imports.
from traits.api import Bool

# Microdrop package imports.
from device_viewer.consts import DEVICE_VIEWER_CAMERA_ACTIVE
from pluggable_protocol_tree.models.column import (
    BaseColumnHandler,
    BaseColumnModel,
    Column,
)
from pluggable_protocol_tree.views.columns.checkbox import CheckboxColumnView

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

VIDEO_CAMERA_ON_KEY = "video_protocol_controls.camera_on"


def camera_wanted(row):
    """Return whether a step wants the live camera on.

    The Video column is the single publisher of DEVICE_VIEWER_CAMERA_ACTIVE
    during a run; a Capture camera lead (capture on, capture_lead_ms > 0)
    is a second reason a step wants the camera, besides row.video.
    """
    lead_ms = int(getattr(row, "capture_lead_ms", 0) or 0)

    return bool(getattr(row, "video", False)) or (
        bool(getattr(row, "capture", False)) and lead_ms > 0
    )


class VideoColumnModel(BaseColumnModel):
    """Per-step camera-on flag stored as a Bool on each row."""

    def trait_for_row(self):
        return Bool(bool(self.default_value), desc="Live camera feed during step")


class VideoHandler(BaseColumnHandler):
    """Publishes camera on/off only when camera_wanted(row) flips between
    steps — the one publisher of camera state during a run, covering both
    the Video checkbox and a Capture camera lead. Choosing the camera
    source at run start/end over DEVICE_VIEWER_CAMERA_SELECT_SOURCE is
    left to other columns (see capture_column's header for the sequence).

    Priority 10 — runs in the earliest bucket so the camera is on
    before V/F (priority 20) or RoutesHandler (priority 30). Fire and
    forget — DEVICE_VIEWER_CAMERA_ACTIVE has no ack topic; the legacy
    code in protocol_grid/services/utils.py is also fire-and-forget.

    Cross-step state is held in ctx.protocol.scratch[VIDEO_CAMERA_ON_KEY]
    so the change-detection survives across multiple steps of the same
    protocol run, and is reset cleanly between runs (scratch is per-run).
    A preview publishes nothing and leaves that state unset, so its end hook
    leaves the camera as the user had it.

    Note on hook ordering at protocol end: this handler shares priority 10
    with RecordHandler. on_protocol_end hooks at the same priority run in
    parallel inside the executor's thread pool. The race is benign because
    each cleanup publishes to an independent topic (camera vs recording);
    if you add a hook at priority 10 that needs to run before/after this
    one, give it a different priority rather than relying on dict order.
    """

    priority = 10
    # No wait_for_topics — fire-and-forget; list stays empty (inherited default).

    def on_pre_step(self, row, ctx):
        """Publish camera state only when camera_wanted(row) flips from the
        previous step.

        `ctx` here is a StepContext; protocol-scoped scratch is accessed via
        `ctx.protocol.scratch`.
        """
        if getattr(ctx.protocol, "preview_mode", False):
            return

        desired = camera_wanted(row)
        last = bool(ctx.protocol.scratch.get(VIDEO_CAMERA_ON_KEY, False))

        if desired == last:
            return

        publish_message(
            topic=DEVICE_VIEWER_CAMERA_ACTIVE,
            message="true" if desired else "false",
        )
        ctx.protocol.scratch[VIDEO_CAMERA_ON_KEY] = desired

    def on_protocol_end(self, ctx):
        """Turn the camera off if the protocol ended with it on.

        `ctx` here is a ProtocolContext; scratch is accessed directly via
        `ctx.scratch` (not `ctx.protocol.scratch`).
        """
        if ctx.scratch.get(VIDEO_CAMERA_ON_KEY, False):  # camera left on
            publish_message(
                topic=DEVICE_VIEWER_CAMERA_ACTIVE,
                message="false",
            )
            ctx.scratch[VIDEO_CAMERA_ON_KEY] = False


def make_video_column():
    return Column(
        model=VideoColumnModel(
            col_id="video",
            col_name="Video",
            default_value=False,
        ),
        view=CheckboxColumnView(),
        handler=VideoHandler(),
    )
