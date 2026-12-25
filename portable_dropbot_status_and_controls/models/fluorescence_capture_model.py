# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free state for the Fluorescence Capture pane: one row per filter-wheel
position (Capture tick, LED %, auto exposure, exposure) on the shared
capture-pane state (see capture_pane_model.py), keyed by filter_position —
plus the Manual controls: the wheel and camera exposure set directly
(applied live; the LED is the status pane's Light control) and a single
frame grabbed on demand, with the camera's readback on show.
Trait mutations are safe from any thread — attach_step/detach_step are
called from the message handler's Dramatiq worker thread; only Qt object
creation needs the GUI thread (see the controller)."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Enum,
    Event,
    Float,
    HasTraits,
    Int,
    Property,
    Range,
    Str,
)

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    FILTER_POSITIONS,
    FLUORESCENCE_DEFAULT_EXPOSURE_MS,
    FLUORESCENCE_DEFAULT_LED_PERCENT,
    FLUORESCENCE_EXPOSURE_MS_BOUNDS,
    FLUORESCENCE_LED_PERCENT_BOUNDS,
    FluorescenceStepCapture,
    filter_label,
)

# Local imports.
from ..consts import (
    DEFAULT_FLUORESCENCE_EXPOSURE_RANGE,
    FLUORESCENCE_EXPOSURE_RANGES,
    PORTABLE_DROPBOT_IMAGE,
)
from .capture_pane_model import CapturePaneModel, CaptureRow

#: request_ids of the Manual controls' camera requests: a plain exposure
#: change, and leaving auto exposure at the exposure auto chose.
MANUAL_CAMERA_REQUEST_ID = "manual"
MANUAL_HOLD_EXPOSURE_REQUEST_ID = "manual-hold-exposure"


class FluorescenceRow(CaptureRow):
    """One filter-wheel position as a table row."""

    KEY_NAME = "filter_position"

    #: Filter-wheel position (FILTER_POSITIONS) — the identity of the row.
    filter_position = Int
    #: Read-only Filter column: the dye, "FAM".
    filter_label = Property(Str, observe="filter_position")
    led_percent = Range(
        *FLUORESCENCE_LED_PERCENT_BOUNDS,
        FLUORESCENCE_DEFAULT_LED_PERCENT,
        desc="Fluorescence LED level, percent of full scale",
        setting=True,
    )
    exposure_ms = Range(
        *FLUORESCENCE_EXPOSURE_MS_BOUNDS,
        FLUORESCENCE_DEFAULT_EXPOSURE_MS,
        desc="Camera exposure for this filter position, milliseconds",
        setting=True,
    )
    #: True = the camera's auto exposure; exposure_ms is then unused.
    auto_exposure = Bool(True, desc="Camera auto exposure", setting=True)

    def _get_filter_label(self):
        return filter_label(self.filter_position)

    def capture_entry(self):
        return {
            "filter_position": self.filter_position,
            "led_percent": int(self.led_percent),
            "exposure_ms": None if self.auto_exposure else float(self.exposure_ms),
            # The camera (the Pi's DH Camera) has no software focus control;
            # None leaves it on its own focus.
            "focus_distance": None,
        }

    def load_step_entry(self, entry):
        self.led_percent = entry.led_percent
        self.auto_exposure = entry.exposure_ms is None

        if entry.exposure_ms is not None:
            self.exposure_ms = entry.exposure_ms


class FluorescenceResultRow(HasTraits):
    """One saved frame: the filter it was taken through and a file link."""

    #: Filter-wheel position the frame was captured through.
    filter_position = Int
    #: Read-only Filter column: the dye, "FAM".
    filter_label = Property(Str, observe="filter_position")
    path = Str
    #: `path`'s file name, for the table; `path` is what open_file uses.
    file = Str
    #: Fired by the File column's link; the controller opens `path`.
    open_file = Event

    def _get_filter_label(self):
        return filter_label(self.filter_position)


class PortableDropbotFluorescenceCaptureModel(CapturePaneModel):
    """One row per filter-wheel position on the shared capture-pane state
    (see CapturePaneModel)."""

    DEFAULT_ICON_PATH = PORTABLE_DROPBOT_IMAGE
    ROW_CLASS = FluorescenceRow
    STEP_CAPTURE_MODEL = FluorescenceStepCapture
    STEP_CELL_NAME = "fluorescence_capture"
    EXPOSURE_RANGES = FLUORESCENCE_EXPOSURE_RANGES

    step_capture_taken_note = Str(
        "This step captures PMT — a step runs one capture; clear its "
        "PMT Start/End ticks to capture fluorescence here."
    )

    #: Which span the exposure sliders cover: a narrow range makes the
    #: 0.1 ms notches easy to hit, a wide one reaches long exposures.
    exposure_range = Enum(
        DEFAULT_FLUORESCENCE_EXPOSURE_RANGE,
        tuple(FLUORESCENCE_EXPOSURE_RANGES),
        desc="Span of the Exposure sliders; a narrow one makes 0.1 ms steps easy",
    )

    # ---- Manual controls ------------------------------------------------
    #: Chevron toggle for the Manual controls group.
    show_manual = Bool(False)
    #: Moves the wheel as soon as it changes.
    manual_filter_position = Enum(
        FILTER_POSITIONS, desc="Filter the wheel moves to when picked"
    )
    #: True while manual_filter_position is being set to mirror the wheel's
    #: actual position (homing, or a capture's teardown) rather than a user
    #: pick — the controller must not publish a move for this change.
    syncing_filter_position = Bool(False)
    home_filter_button = Button("Home filter")
    #: The camera settings below are applied as soon as any of them changes.
    manual_auto_exposure = Bool(True, desc="Camera auto exposure")
    #: True while manual_auto_exposure is being set to mirror the camera's
    #: return to auto (a capture's teardown) rather than a user tick — the
    #: controller must not publish a camera request for this change.
    syncing_auto_exposure = Bool(False)
    manual_exposure_ms = Range(
        *FLUORESCENCE_EXPOSURE_MS_BOUNDS,
        FLUORESCENCE_DEFAULT_EXPOSURE_MS,
        desc="Camera exposure, milliseconds; applied as it changes",
    )
    #: The manual exposure slider's upper bound, from the exposure range.
    manual_exposure_max = Property(Float, observe="exposure_range")
    manual_capture_button = Button("Capture frame")
    #: request_id of the manual frame in flight; empty when none is.
    manual_capture_request_id = Str("")
    #: The camera's last readback of any exposure request (manual or a
    #: capture's) — what the camera actually took, or why it refused.
    camera_readback = Str("-", desc="The camera's last exposure readback")
    #: True while the camera is on auto and reporting the exposure auto
    #: chose — only then can leaving auto hold that exposure.
    auto_exposure_reported = Bool(False)

    def _get_manual_exposure_max(self):
        return self.EXPOSURE_RANGES[self.exposure_range]

    def sync_filter_position(self, position):
        """Set manual_filter_position to the wheel's actual position (home,
        or a capture's teardown) without the controller publishing a
        redundant move request for it."""
        self.syncing_filter_position = True

        try:
            self.manual_filter_position = position
        finally:
            self.syncing_filter_position = False

    def sync_auto_exposure(self):
        """Tick manual_auto_exposure because the camera is back on auto,
        without the controller publishing a redundant request for it."""
        self.syncing_auto_exposure = True

        try:
            self.manual_auto_exposure = True
        finally:
            self.syncing_auto_exposure = False

    def finish_manual_capture(self, request_id):
        """Release Capture frame if `request_id` is the manual frame in
        flight; return whether it was (False: answered or replaced)."""
        if not request_id or request_id != self.manual_capture_request_id:
            return False

        self.manual_capture_request_id = ""

        return True

    def manual_camera_request(self, hold_auto_exposure=False):
        """The manual exposure as a CameraControlsRequest payload; None
        means auto, and focus always stays the camera's own.
        `hold_auto_exposure` leaves auto at the exposure auto last chose."""
        request_id = (
            MANUAL_HOLD_EXPOSURE_REQUEST_ID
            if hold_auto_exposure
            else MANUAL_CAMERA_REQUEST_ID
        )

        return {
            "request_id": request_id,
            "exposure_ms": (
                None if self.manual_auto_exposure else float(self.manual_exposure_ms)
            ),
            "hold_auto_exposure": hold_auto_exposure,
            "focus_distance": None,
        }

    def show_camera_readback(self, applied):
        """Show a CameraControlsApplied readback on the readback line."""
        if not applied.ok:
            self.camera_readback = f"FAILED: {applied.error or 'not applied'}"

            return

        exposure = (
            "" if applied.exposure_ms is None else f"{applied.exposure_ms:.1f} ms"
        )

        self.auto_exposure_reported = (
            applied.exposure_auto and applied.exposure_ms is not None
        )

        if applied.exposure_auto:
            exposure = f"auto ({exposure})" if exposure else "auto"

        self.camera_readback = f"exposure {exposure or 'unknown'}"

        # Only a capture's teardown, returning the camera to auto, sends no
        # request_id; the manual exposure no longer holds after it.
        if applied.exposure_auto and not applied.request_id:
            self.sync_auto_exposure()

        # Leaving auto: the slider takes the exposure auto had chosen, so the
        # operator sees it and carries on from there.
        if (
            applied.request_id == MANUAL_HOLD_EXPOSURE_REQUEST_ID
            and applied.exposure_ms is not None
        ):
            low, high = FLUORESCENCE_EXPOSURE_MS_BOUNDS
            exposure_ms = min(max(applied.exposure_ms, low), high)

            self.widen_exposure_range_to(exposure_ms)
            self.manual_exposure_ms = exposure_ms

    def widen_exposure_range_to(self, exposure_ms):
        """Switch to the narrowest exposure range reaching `exposure_ms`, if
        the current one stops short of it (the slider pins at its end
        otherwise)."""
        if exposure_ms <= self.EXPOSURE_RANGES[self.exposure_range]:
            return

        self.exposure_range = min(
            (
                label
                for label, top in self.EXPOSURE_RANGES.items()
                if top >= exposure_ms
            ),
            key=self.EXPOSURE_RANGES.get,
            default=max(self.EXPOSURE_RANGES, key=self.EXPOSURE_RANGES.get),
        )

    def add_manual_frame(self, path):
        """Add a manual frame grab as its own results run."""
        row = FluorescenceResultRow(
            filter_position=self.manual_filter_position,
            path=str(path),
            file=Path(path).name,
        )

        self.append_result_frame([row], label="manual")

    def _rows_default(self):
        # A default never notifies, so _apply_exposure_range misses these.
        exposure_max = self.EXPOSURE_RANGES[self.exposure_range]

        return [
            FluorescenceRow(filter_position=position, exposure_max=exposure_max)
            for position in FILTER_POSITIONS
        ]

    def capture_request(self, request_id="", label=""):
        """Ticked filters as a FluorescenceCaptureRequest payload; an empty
        directory means the current experiment directory."""
        return {
            "entries": self.capture_entries(),
            "request_id": request_id,
            "label": label,
            "directory": "",
            "park_motor": self.park_motor,
        }

    def add_result_frame(self, done):
        """Append a capture's saved frames as a new results frame and show
        it."""
        rows = [
            FluorescenceResultRow(
                filter_position=frame.filter_position,
                path=frame.path,
                file=Path(frame.path).name,
            )
            for frame in done.frames
        ]

        self.append_result_frame(rows, label=done.label)
