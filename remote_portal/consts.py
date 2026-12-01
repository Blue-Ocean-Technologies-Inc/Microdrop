# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# The join lease is shared with the remote-join status plugin, and the
# store's known_hosts with Sync Remote Experiments; re-exported here for the
# portal's own modules.

# Microdrop utils imports.
from microdrop_utils.remote_join_keys import JOIN_LEASE_KEY as JOIN_LEASE_KEY
from microdrop_utils.remote_join_keys import JOIN_LEASE_TTL_S as JOIN_LEASE_TTL_S
from microdrop_utils.ssh_options import CONNECTIONS_DIRNAME as CONNECTIONS_DIRNAME
from microdrop_utils.ssh_options import DEFAULT_SSH_PORT as DEFAULT_SSH_PORT
from microdrop_utils.ssh_options import KNOWN_HOSTS_FILENAME as KNOWN_HOSTS_FILENAME

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])

#: The node of the portal's preferences, kept in their own file.
PREFERENCES_PATH = "microdrop.remote_portal"
SHOW_AT_STARTUP_PREFERENCE_PATH = f"{PREFERENCES_PATH}.show_at_startup"

#: The portal's own preferences file in the application home. Every process
#: saves its start-time copy of preferences.ini when it stops, which would
#: undo a toggle changed meanwhile; only the portal and its pane write this one.
PREFERENCES_FILENAME = "remote_portal.ini"

#: "1"/"0" (or true/false, yes/no) forces the portal on or off at startup,
#: whatever the saved preference says.
PORTAL_ENV_VAR = "MICRODROP_REMOTE_PORTAL"
ENV_TRUE_VALUES = ("1", "true", "yes", "on")
ENV_FALSE_VALUES = ("0", "false", "no", "off")

#: What the store's folder in the application home holds besides
#: KNOWN_HOSTS_FILENAME.
CONNECTIONS_FILENAME = "connections.json"
KEYS_DIRNAME = "keys"
DEVICES_DIRNAME = "devices"

#: How long one ssh call to a joined Pi may take; for a download, how long
#: it may go without receiving anything (a large one takes what it needs).
TRANSFER_TIMEOUT_S = 60

#: How much of a download is read at a time, and how often (s) its stall
#: watchdog looks.
TRANSFER_CHUNK_BYTES = 256 * 1024
TRANSFER_STALL_CHECK_S = 1

#: How long (s) a pull's rsync may go without receiving anything.
PULL_TIMEOUT_S = 30

#: How long (s) one pull's rsync may run in all, however steadily files
#: arrive, and how often (s) its watchdog looks for that or a stop.
PULL_RUN_LIMIT_S = 600
PULL_WATCH_INTERVAL_S = 0.2

#: How long (s) an ended pull's rsync has to exit before it is killed.
PULL_KILL_GRACE_S = 2

#: Hex digits of a file's SHA-256 added to its name when another file with
#: different content already holds that name.
SHORT_HASH_LENGTH = 8

#: Bumped when the layout of a saved connection changes incompatibly.
CONNECTIONS_SCHEMA_VERSION = 1

#: The RemoteConnection traits saved in connections.json. Keys an older
#: file holds beyond these (``mode``, ``remote_pixi``) are ignored.
SAVED_CONNECTION_TRAITS = (
    "id",
    "name",
    "host",
    "port",
    "username",
    "key_path",
    "host_key_fingerprint",
    "remote_repo_dir",
    "last_used",
)

#: The user every portable DropBot image ships with.
DEFAULT_USERNAME = "portable-dropbot-user"
CONNECT_TIMEOUT_S = 10

#: Most keys one "Add connection…" offers the Pi before asking for the
#: password: OpenSSH's PerSourcePenalties (or fail2ban) drop a source that
#: fails many logins, which would also lose the password step.
MAX_KEY_ATTEMPTS = 5

#: Each Pi's launcher checkout; its ``src`` says the Pi's MicroDrop version.
DEFAULT_REMOTE_LAUNCHER = "~/Desktop/pixi-microdrop/microdrop-py"

#: How long the ssh forward gets to close before it is killed.
STOP_TIMEOUT_S = 10

#: What the portal hands back to the launch.
LAUNCH_QUIT = "quit"
LAUNCH_LOCAL = "local"
LAUNCH_JOIN = "join"

#: The forward's end on this computer, and how long the Pi's Redis gets to
#: answer through it.
LOOPBACK_HOST = "127.0.0.1"
JOIN_TIMEOUT_S = 15

#: Seconds between attempts to bring a joined Pi back; the last repeats.
FORWARD_BACKOFF_S = (1, 2, 4, 8, 15)

#: Seconds of outage after which the link to a joined Pi counts as lost;
#: the Pi drops this computer's join lease by then.
LINK_LOST_AFTER_S = JOIN_LEASE_TTL_S

#: Seconds of outage after which what queued up for this process on the Pi
#: is dropped at the relink rather than replayed.
BACKLOG_STALE_AFTER_S = 10

#: Seconds after a relink during which a client's report of a lost link is
#: taken as a straggler of the outage just ended; shorter than a renewal.
LINK_DOWN_DEBOUNCE_S = 5

#: The ssh forward's line for a connection the Pi refused (Redis down).
SSH_CHANNEL_OPEN_FAILED = "open failed"

#: How long the card's check waits to read the join lease off the Pi's
#: Redis before it gives up and lets the join decide.
LEASE_READ_TIMEOUT_S = 3

PORTAL_TITLE = "MicroDrop — Choose Where to Run"
ADD_CONNECTION_TITLE = "Add Portable DropBot"

#: The add dialog's opening status line.
ADD_CONNECTION_HINT = (
    "A key that already logs in to the Pi (the file chosen, else the first in "
    "~/.ssh that works) installs a new key for this connection; nothing of it "
    "is saved."
)
