# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Fluorescence Capture pane's message handler: progress highlights the
row being captured (shared with every capture pane — see
capture_pane_message_handler.py), and a finished capture clears the
highlight, records the saved-to folder and adds a result frame only when
the request was not refused."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    FluorescenceCapturedFrame,
    FluorescenceCaptureDone,
    FluorescenceCaptureProgress,
)
from portable_dropbot_status_and_controls.consts import MANUAL_FRAME_PROGRESS
from portable_dropbot_status_and_controls.message_handlers import (
    fluorescence_capture_message_handler as mod,
)
from portable_dropbot_status_and_controls.models.fluorescence_capture_model import (
    FluorescenceRow,
    PortableDropbotFluorescenceCaptureModel,
)


@pytest.fixture
def handler(request):
    model = PortableDropbotFluorescenceCaptureModel()
    h = mod.PortableDropbotFluorescenceCaptureMessageHandler(
        model=model, name=f"test_{request.node.name}"
    )
    yield h
    h.teardown()


def test_progress_highlights_the_active_row_and_sets_the_stage(handler):
    handler.model.rows = [
        FluorescenceRow(filter_position=1),
        FluorescenceRow(filter_position=2),
    ]

    handler._on_fluorescence_capture_progress_triggered(
        FluorescenceCaptureProgress(
            request_id="r1", index=0, total=2, filter_position=2, stage="camera"
        ).model_dump_json()
    )

    assert handler.model.capturing is True
    assert [r.active for r in handler.model.rows] == [False, True]
    assert handler.model.progress == "Filter CY5 (1/2): camera"


def test_done_clears_highlight_and_adds_a_result_frame(handler):
    handler.model.rows = [FluorescenceRow(filter_position=1)]
    handler.model.mark_active_row(1)

    handler._on_fluorescence_capture_done_triggered(
        FluorescenceCaptureDone(
            request_id="r1",
            ok=True,
            label="manual",
            directory="/tmp/flu",
            frames=[
                FluorescenceCapturedFrame(filter_position=1, path="/tmp/flu/a.png")
            ],
        ).model_dump_json()
    )

    assert handler.model.capturing is False
    assert all(not r.active for r in handler.model.rows)
    assert handler.model.results_directory == "/tmp/flu"
    assert [r.path for r in handler.model.results] == ["/tmp/flu/a.png"]
    assert handler.model.progress == "1 frame(s) saved"


def test_done_refused_does_not_touch_directory_or_results(handler):
    handler._on_fluorescence_capture_done_triggered(
        FluorescenceCaptureDone(
            request_id="r1", ok=False, directory="", frames=[], error="busy"
        ).model_dump_json()
    )

    assert handler.model.results_directory == ""
    assert handler.model.result_frames == []
    assert handler.model.progress == "FAILED: busy"


def test_done_with_a_final_filter_position_syncs_the_manual_pick(handler):
    """A table/protocol capture (or its park teardown) may leave the wheel
    somewhere other than the manual pick's stale value; the pane must follow
    it (#bug: manual pick not updated) without going through a move
    request — sync_filter_position guards that, not this handler."""
    handler.model.manual_filter_position = 1

    handler._on_fluorescence_capture_done_triggered(
        FluorescenceCaptureDone(
            request_id="r1", ok=True, directory="/tmp/flu", final_filter_position=4
        ).model_dump_json()
    )

    assert handler.model.manual_filter_position == 4


def test_done_without_a_final_filter_position_leaves_the_manual_pick_alone(handler):
    handler.model.manual_filter_position = 2

    handler._on_fluorescence_capture_done_triggered(
        FluorescenceCaptureDone(
            request_id="r1", ok=False, directory="", frames=[], error="busy"
        ).model_dump_json()
    )

    assert handler.model.manual_filter_position == 2


def _saved(path, request_id):
    return json.dumps({"path": path, "type": "image", "request_id": request_id})


def test_saved_manual_frame_releases_the_button_and_is_listed(handler, tmp_path):
    handler.model.manual_capture_request_id = "manual-1"
    handler.model.progress = MANUAL_FRAME_PROGRESS

    handler._on_media_captured_triggered(_saved(str(tmp_path / "a.png"), "manual-1"))

    assert handler.model.manual_capture_request_id == ""
    assert handler.model.results_directory == str(tmp_path)
    assert [row.file for row in handler.model.results] == ["a.png"]
    assert handler.model.progress == "manual frame saved: a.png"


def test_joined_manual_frame_releases_the_button_only(handler, monkeypatch):
    """The portable's file is not on this computer: nothing to list."""
    monkeypatch.setattr(mod, "is_joined_remote", lambda: True)
    handler.model.manual_capture_request_id = "manual-1"
    handler.model.progress = MANUAL_FRAME_PROGRESS

    handler._on_media_captured_triggered(_saved("/home/pi/E/a.png", "manual-1"))

    assert handler.model.manual_capture_request_id == ""
    assert handler.model.result_frames == []
    assert handler.model.results_directory == ""
    assert handler.model.progress == "manual frame saved on the portable: a.png"


@pytest.mark.parametrize("joined", [True, False])
def test_a_late_manual_frame_keeps_a_newer_captures_status(
    handler, monkeypatch, joined
):
    monkeypatch.setattr(mod, "is_joined_remote", lambda: joined)
    handler.model.manual_capture_request_id = "manual-1"
    handler.model.progress = "FAILED: no filter"

    handler._on_media_captured_triggered(_saved("/home/pi/E/a.png", "manual-1"))

    assert handler.model.manual_capture_request_id == ""
    assert handler.model.progress == "FAILED: no filter"


def test_another_captures_file_leaves_the_manual_frame_waiting(handler):
    handler.model.manual_capture_request_id = "manual-1"

    handler._on_media_captured_triggered(_saved("/home/pi/E/a.png", "r1:0"))

    assert handler.model.manual_capture_request_id == "manual-1"
