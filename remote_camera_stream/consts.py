# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Constants for the remote_camera_stream plugin."""

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

# The plugin reads and writes raw keys on the Pi's Redis (see
# microdrop_utils.remote_camera_keys); it publishes and subscribes to no
# topics.
ACTOR_TOPIC_DICT = {}

#: How often (s) the portable checks whether a joined computer watches.
POLL_INTERVAL_S = 2

#: Socket timeouts (s) of the plugin's Redis clients: a dead link must not
#: hold a thread, or the plugin's stop, for long.
REDIS_SOCKET_TIMEOUT_S = 2

#: How long (s) the plugin's stop waits for the portable's publisher.
PUBLISHER_STOP_TIMEOUT_S = 5

#: How long (s) the portable's camera may deliver no frame while watched
#: before the viewer is told it is off.
CAMERA_OFF_AFTER_S = 3

#: How long (ms) the viewer's read waits for a new frame, and its socket
#: timeout (s), longer than that wait.
XREAD_BLOCK_MS = 1000
READER_SOCKET_TIMEOUT_S = 3

#: How long (s) the viewer waits for an entry before it shows no picture.
FEED_STALE_S = 5

#: How long (s) the viewer waits after a failed read before the next.
READ_RETRY_S = 1

#: How often (s) each side logs its frame rate and sizes (debug).
STATS_LOG_INTERVAL_S = 10

#: The joined computer's one camera source's key; its dropdown label is
#: microdrop_utils.remote_camera_keys.portable_camera_label.
SOURCE_KEY = "portable"

#: The stream's status line on the joined computer's camera panel.
STATUS_WAITING = "Waiting for the portable's camera"
STATUS_STREAMING = "Streaming"
STATUS_CAMERA_OFF = "The portable's camera is off"
STATUS_NO_PICTURE = "No picture from the portable"
STATUS_LINK_DOWN = "Cannot reach the portable"
