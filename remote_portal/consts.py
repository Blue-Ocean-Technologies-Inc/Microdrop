# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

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

#: The store's folder in the application home, and what it holds.
CONNECTIONS_DIRNAME = "remote_connections"
CONNECTIONS_FILENAME = "connections.json"
KNOWN_HOSTS_FILENAME = "known_hosts"
KEYS_DIRNAME = "keys"

#: Bumped when the layout of a saved connection changes incompatibly.
CONNECTIONS_SCHEMA_VERSION = 1

#: The RemoteConnection traits saved in connections.json.
SAVED_CONNECTION_TRAITS = (
    "id",
    "name",
    "host",
    "port",
    "username",
    "key_path",
    "host_key_fingerprint",
    "remote_repo_dir",
    "remote_pixi",
    "mode",
    "last_used",
)

#: The user every portable DropBot image ships with.
DEFAULT_USERNAME = "portable-dropbot-user"
DEFAULT_SSH_PORT = 22
CONNECT_TIMEOUT_S = 10

#: Each Pi's launcher checkout; the mirror worktree sits beside its ``src``.
DEFAULT_REMOTE_LAUNCHER = "~/Desktop/pixi-microdrop/microdrop-py"
DEFAULT_REMOTE_PIXI = "~/.pixi/bin/pixi"
REMOTE_WORKTREE = "src-remote-demo"

#: How long a Pi's ssh must stay up after starting its app to count as
#: started: a refused login, a taken Redis port or a failed launch ends it
#: sooner.
REMOTE_START_CHECK_S = 5

#: How long a Pi's app gets to shut its board down after the Ctrl+C.
STOP_TIMEOUT_S = 10
CTRL_C = b"\x03"

#: Mirror: the Pi keeps its full app on its own screen and its own
#: Preferences govern its backend. Takeover: the Pi runs the bare backend.
#: Join: the Pi's MicroDrop is already running, its Redis included; this GUI
#: attaches to it without restarting or syncing anything.
MODE_MIRROR = "mirror"
MODE_TAKEOVER = "takeover"
MODE_JOIN = "join"
MODE_LABELS = {
    MODE_MIRROR: "Mirror (Pi keeps its screen)",
    MODE_TAKEOVER: "Takeover (Pi runs headless)",
    MODE_JOIN: "Join (Pi's running MicroDrop)",
}

#: What the portal hands back to the launch.
LAUNCH_QUIT = "quit"
LAUNCH_LOCAL = "local"
LAUNCH_REMOTE = "remote"
LAUNCH_JOIN = "join"

#: Join: the forward's end on this computer, and how long the Pi's Redis gets
#: to answer through it.
LOOPBACK_HOST = "127.0.0.1"
JOIN_TIMEOUT_S = 15

PORTAL_TITLE = "MicroDrop — Choose Where to Run"
ADD_CONNECTION_TITLE = "Add Portable DropBot"

#: The add dialog's opening status line.
ADD_CONNECTION_HINT = (
    "A key that already logs in to the Pi (the file chosen, else the first in "
    "~/.ssh that works) installs a new key for this connection; nothing of it "
    "is saved."
)
