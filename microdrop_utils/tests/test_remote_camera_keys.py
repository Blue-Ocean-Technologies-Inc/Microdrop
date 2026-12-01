# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The remote camera stream's keys: viewer requests and stream entries."""

# Standard library imports.
import json

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import (
    CAMERA_OFF_STATUS,
    CAMERA_STREAM_FPS_RANGE,
    CAMERA_STREAM_PRESETS,
    CAMERA_STREAM_QUALITY_RANGE,
    CAMERA_STREAM_WIDTH_RANGE,
    DEFAULT_CAMERA_STREAM_PRESET,
    frame_entry_fields,
    parse_stream_entry,
    parse_viewer_value,
    request_for_preset,
    status_entry_fields,
)


def test_preset_request_round_trips_through_the_viewer_value():
    request = request_for_preset("High", viewer="abc")

    parsed = parse_viewer_value(request.to_value().encode())

    assert parsed.settings() == CAMERA_STREAM_PRESETS["High"]
    assert parsed.host == request.host
    assert parsed.viewer == "abc"


def test_unknown_preset_gets_the_default():
    request = request_for_preset("Ultra")

    assert request.settings() == CAMERA_STREAM_PRESETS[DEFAULT_CAMERA_STREAM_PRESET]
    assert request.viewer


def test_viewer_value_is_clamped_to_the_allowed_bounds():
    value = json.dumps({"host": "laptop", "width": 99999, "fps": 0, "quality": -5})

    parsed = parse_viewer_value(value)

    assert parsed.width == CAMERA_STREAM_WIDTH_RANGE[1]
    assert parsed.fps == CAMERA_STREAM_FPS_RANGE[0]
    assert parsed.quality == CAMERA_STREAM_QUALITY_RANGE[0]


def test_missing_settings_fall_back_to_the_default_preset():
    parsed = parse_viewer_value(json.dumps({"host": "laptop"}))

    assert parsed.settings() == CAMERA_STREAM_PRESETS[DEFAULT_CAMERA_STREAM_PRESET]


def test_absent_or_unreadable_viewer_values_are_no_request():
    assert parse_viewer_value(None) is None
    assert parse_viewer_value(b"not json") is None
    assert parse_viewer_value(json.dumps([1, 2])) is None
    assert parse_viewer_value(json.dumps({"width": "wide"})) is None


def test_frame_entry_round_trips_as_redis_returns_it():
    fields = frame_entry_fields(b"\xff\xd8jpeg", 7, (640, 360), (1920, 1080), 12.5)
    as_returned = {
        key.encode(): value if isinstance(value, bytes) else str(value).encode()
        for key, value in fields.items()
    }

    entry = parse_stream_entry(as_returned)

    assert entry.jpeg == b"\xff\xd8jpeg"
    assert (entry.seq, entry.width, entry.height) == (7, 640, 360)
    assert (entry.source_width, entry.source_height) == (1920, 1080)
    assert entry.timestamp == 12.5
    assert entry.status == ""


def test_status_entry_has_no_frame():
    entry = parse_stream_entry(
        {
            k.encode(): v.encode()
            for k, v in status_entry_fields(CAMERA_OFF_STATUS).items()
        }
    )

    assert entry.status == CAMERA_OFF_STATUS
    assert entry.jpeg == b""


def test_unreadable_numbers_read_zero():
    entry = parse_stream_entry({b"seq": b"x", b"t": b"later", b"jpeg": b"j"})

    assert entry.seq == 0
    assert entry.timestamp == 0.0
