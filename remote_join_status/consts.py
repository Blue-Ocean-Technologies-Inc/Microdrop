# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Constants for the remote_join_status plugin."""

# Standard library imports.
from pathlib import Path

# Third-party imports.
from pydantic import BaseModel

# Microdrop style imports.
from microdrop_style.colors import (
    ACCENT_COLOR,
    ERROR_COLOR,
    GREY,
    INFO_COLOR,
    TEAL,
    WARNING_COLOR,
)
from microdrop_style.icons.icons import (
    ICON_CAST_CONNECTED,
    ICON_EXPAND_MORE,
    ICON_LINK_OFF,
    ICON_LOCK,
    ICON_LOCK_OPEN,
    ICON_LOCK_PERSON,
    ICON_SCREEN_SHARE,
    ICON_SYNC_PROBLEM,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

# The plugin reads and writes raw keys on Redis (see
# microdrop_utils.remote_join_keys); it subscribes to no topics.
ACTOR_TOPIC_DICT = {}

#: Published by a joined computer once its link to the portable is back and
#: its routes are restored: each of its mirrors asks the portable for its
#: state again. Only the publishing process acts on it.
REMOTE_JOIN_RESYNC_REQUEST = "ui/remote_join/resync_request"


class RemoteJoinResyncRequestMessage(BaseModel):
    """Payload for REMOTE_JOIN_RESYNC_REQUEST."""

    # SESSION_LISTENER_QUEUE of the joined process asking its mirrors.
    origin: str


remote_join_resync_request_publisher = ValidatedTopicPublisher(
    topic=REMOTE_JOIN_RESYNC_REQUEST,
    validator_class=RemoteJoinResyncRequestMessage,
)

#: Which side of a join this MicroDrop is: the portable whose Redis a
#: computer joined, or the computer that joined it.
ROLE_HOST = "host"
ROLE_CLIENT = "client"

#: How often (s) the poller reads the keys, and refreshes this computer's
#: input lock.
POLL_INTERVAL_S = 2

#: Socket timeouts (s) of the poller's Redis client: a dead link must not
#: hold the poller, or the plugin's stop, for long.
REDIS_SOCKET_TIMEOUT_S = 2

#: How long (s) the plugin's stop waits for the poller to finish.
POLLER_STOP_TIMEOUT_S = 5

#: Status-bar glyphs (Material Symbols ligatures).
HOST_GLYPH = ICON_SCREEN_SHARE
HOST_LOCKED_GLYPH = ICON_LOCK_PERSON
CLIENT_GLYPH = ICON_CAST_CONNECTED
CLIENT_LOCKED_GLYPH = ICON_LOCK

#: The joined computer's glyphs while its link to the portable is down:
#: reconnecting, then lost (no answer for longer than the join lease lives).
CLIENT_RECONNECTING_GLYPH = ICON_SYNC_PROBLEM
CLIENT_LOST_GLYPH = ICON_LINK_OFF

#: Glyph colours: a join is active whenever the icon shows; amber while the
#: portable's inputs are locked, teal while new computers may sign in, blue while
#: the link is reconnecting, red once lost.
JOINED_GLYPH_COLOR = ACCENT_COLOR
LOCKED_GLYPH_COLOR = WARNING_COLOR
ENROLLMENT_GLYPH_COLOR = TEAL["light"]
RECONNECTING_GLYPH_COLOR = INFO_COLOR
LOST_GLYPH_COLOR = ERROR_COLOR

#: How long (ms) the notice that the portable is unreachable stays up; the
#: icon keeps saying so after it closes.
LINK_LOST_NOTICE_MS = 15000

#: How long (ms) after the bar takes the icon its placement is logged, once
#: the bar has laid it out.
ICON_PLACEMENT_LOG_DELAY_MS = 2000

#: What the joined computer's icon says once the Pi's user took the lock.
LOCK_OVERRIDDEN_NOTICE = "Lock overridden on the portable"

#: How long (s) the Pi's Unlock button must be held by default, the range
#: its preference allows, and how often (ms) its progress is redrawn
#: meanwhile.
UNLOCK_HOLD_S = 2
UNLOCK_HOLD_MIN_S = 1
UNLOCK_HOLD_MAX_S = 10
UNLOCK_PROGRESS_INTERVAL_MS = 50

#: The input-lock overlay's tint over the window (RGBA); faint, so the
#: window stays readable.
OVERLAY_SHADE_RGBA = (0, 0, 0, 25)

#: The amber frame round the locked window (RGBA).
OVERLAY_FRAME_RGBA = (255, 160, 0, 230)

#: The width of that frame (px).
OVERLAY_FRAME_PX = 4

#: The overlay card: its narrowest width (px), the widest share of the
#: window it may take, and its title's size relative to the app font.
LOCK_CARD_MIN_WIDTH_PX = 420
LOCK_CARD_MAX_WINDOW_FRACTION = 0.6
LOCK_CARD_TITLE_FONT_SCALE = 1.3

#: The card's Unlock button: a finger-sized bar (height in px) showing only
#: an unlock glyph (size in px).
UNLOCK_BUTTON_GLYPH = ICON_LOCK_OPEN
UNLOCK_BUTTON_MIN_HEIGHT_PX = 76
UNLOCK_BUTTON_GLYPH_PX = 48

#: The card's minimize button: a finger-sized square (px) with a glyph
#: (size in px) pointing down to the status bar it hides into.
LOCK_CARD_MINIMIZE_GLYPH = ICON_EXPAND_MORE
LOCK_CARD_MINIMIZE_BUTTON_PX = 48
LOCK_CARD_MINIMIZE_GLYPH_PX = 32

#: The gap (px) the details popup keeps from the screen's edges.
DETAILS_SCREEN_MARGIN_PX = 8

DETAILS_TITLE = "Remote Join"

# --- Allow new computers to connect (portable only) ---------------------------

#: The root helper that turns SSH password sign-in on and off, installed by
#: ``system/install.sh``, and the arguments its sudoers rule allows.
SSH_ENROLLMENT_HELPER = "/usr/local/sbin/microdrop-ssh-enrollment"
SSH_ENROLLMENT_ON = "on"
SSH_ENROLLMENT_OFF = "off"
SSH_ENROLLMENT_STATUS = "status"

#: How long (s) one helper call may take; it waits up to 20 s for another.
SSH_ENROLLMENT_TIMEOUT_S = 30

#: How often (s) the helper's state is read while sign-in is on, and how
#: often (s) the countdown is redrawn meanwhile.
SSH_ENROLLMENT_POLL_INTERVAL_S = 10
SSH_ENROLLMENT_TICK_S = 1

#: The portable's public SSH host keys.
SSH_HOST_KEY_GLOB = "/etc/ssh/ssh_host_*_key.pub"

#: Host-key types in the order a joining computer's paramiko prefers them,
#: so the key its Confirm Host Key dialog shows comes first.
SSH_HOST_KEY_TYPE_ORDER = (
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "ssh-rsa",
)

#: Why the switch is disabled before the helper's first answer, and when the
#: helper is missing or sudo refuses it.
SSH_ENROLLMENT_CHECKING_HINT = "Checking…"
SSH_ENROLLMENT_NOT_SET_UP_HINT = "Not set up on this portable"

#: The icon's colour on a portable no computer mirrors.
IDLE_GLYPH_COLOR = GREY["lighter"]

#: Help > Tutorials page, built from docs/remote_join.src.html.
REMOTE_JOIN_TUTORIAL_HTML_PATH = Path(__file__).parent / "docs" / "remote_join.html"
