# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Constants for the remote_capture_fetch plugin.

On a computer joined to a portable DropBot, the portable's camera captures
and recordings, and its self-test results, are copied down as the portable
announces them, into the folder Sync Remote Experiments copies that
portable's experiments into, at the same path under it as on the portable.
"""

# Microdrop package imports.
from device_viewer.consts import (
    DEVICE_VIEWER_CAMERA_STATE,
    DEVICE_VIEWER_MEDIA_CAPTURED,
    DEVICE_VIEWER_RECORDING_STATE,
)
from portable_dropbot_self_tests.consts import SELF_TEST_RESULT

# Microdrop style imports.
from microdrop_style.colors import ACCENT_COLOR
from microdrop_style.icons.icons import ICON_SYNC

# Local imports.
from .models.remote_capture_state import RemoteCaptureState

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")
LISTENER_NAME = f"{PKG}_listener"

# Routed only on a joined computer (see the plugin): the portable announces
# its finished captures, recordings and self-test results, and its
# recording and camera on/off states for this computer's record and camera
# buttons (a joined computer's camera panel publishes no camera state).
ACTOR_TOPIC_DICT = {
    LISTENER_NAME: [
        DEVICE_VIEWER_MEDIA_CAPTURED,
        DEVICE_VIEWER_RECORDING_STATE,
        DEVICE_VIEWER_CAMERA_STATE,
        SELF_TEST_RESULT,
    ]
}

#: What the portable's camera captures and recordings are, as
#: DEVICE_VIEWER_MEDIA_CAPTURED's ``type`` says (device_viewer's MediaType);
#: a self-test result is mirrored only.
MEDIA_TYPE_IMAGE = "image"
MEDIA_TYPE_VIDEO = "video"
MEDIA_TYPE_SELF_TEST = "self_test"

#: The start of the request_id of a capture this computer's capture button
#: asked the portable for, so its card pops up here like a local one.
REMOTE_CAPTURE_REQUEST_PREFIX = "remote_capture_fetch."

#: The name of the portable's experiments folder by default (its
#: EXPERIMENTS_DIR preference), recognised in a file's path when the file
#: is not in the portable's current experiment.
PORTABLE_EXPERIMENTS_DIR_NAME = "Experiments"

#: The folder of a captured file outside the portable's experiments folder,
#: in its current experiment's copy here.
OUTSIDE_EXPERIMENTS_DIR_NAME = "from_portable"

#: How long (s) the fetcher waits for more announced files before pulling
#: them in one rsync run, and how many runs may leave a file out (missing
#: there so far) before it counts as failed.
FETCH_BATCH_DEBOUNCE_S = 1.0
FETCH_PULL_ATTEMPTS = 3

#: A batch is pulled at the latest this long (s) after its first file was
#: queued, or once it holds this many files, however fast more arrive.
FETCH_BATCH_MAX_AGE_S = 3.0
FETCH_BATCH_MAX_FILES = 50

#: How long (s) the plugin's stop waits for the copy under way.
FETCHER_STOP_TIMEOUT_S = 5

#: The status-bar glyph while copies run, and its colour.
FETCHING_GLYPH = ICON_SYNC
FETCHING_GLYPH_COLOR = ACCENT_COLOR

#: Shared in-process between this plugin and the camera panel: the
#: portable's recording and camera states, and each capture once copied here.
remote_capture_state = RemoteCaptureState()
