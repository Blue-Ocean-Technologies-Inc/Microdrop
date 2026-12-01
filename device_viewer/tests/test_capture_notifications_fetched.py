# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A joined portable's capture, once copied here, gets the usual card."""

# Standard library imports.
from pathlib import Path

# Microdrop package imports.
from device_viewer.controllers.capture_notifications_controller import (
    CaptureNotificationsController,
)
from remote_capture_fetch.consts import (
    MEDIA_TYPE_IMAGE,
    MEDIA_TYPE_VIDEO,
    remote_capture_state,
)

# Microdrop utils imports.
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

PHOTO = "C:/experiments/2026_11_30/captures/free_mode.png"
VIDEO = "C:/experiments/2026_11_30/recordings/free_mode.mp4"


def _controller(posted):
    """A controller posting into ``posted``; the caller keeps it alive, as
    the shared state's observer holds it only weakly."""
    return CaptureNotificationsController(
        post_notification=posted.append, viewer_running=lambda name: True
    )


def test_a_fetched_photo_posts_this_process_card():
    posted = []
    controller = _controller(posted)

    remote_capture_state.capture_fetched = {
        "path": PHOTO,
        "type": MEDIA_TYPE_IMAGE,
        "pop_up": True,
    }

    assert controller.remote_capture is remote_capture_state
    assert len(posted) == 1
    assert posted[0]["thumbnail"] == str(Path(PHOTO))
    assert posted[0]["origin"] == SESSION_LISTENER_QUEUE
    assert posted[0]["pop_up"]


def test_a_fetched_recording_posts_a_quiet_video_card():
    posted = []
    controller = _controller(posted)

    remote_capture_state.capture_fetched = {
        "path": VIDEO,
        "type": MEDIA_TYPE_VIDEO,
        "pop_up": False,
    }

    assert controller.remote_capture is remote_capture_state
    assert len(posted) == 1
    assert posted[0]["title"] == "Video saved"
    assert not posted[0]["pop_up"]
