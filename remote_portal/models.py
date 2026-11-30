# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free state of the remote portal. Mutated only on the GUI thread."""

# Standard library imports.
import time
import uuid

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Enum,
    File,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Password,
    Property,
    Str,
    observe,
)

# Local imports.
from .consts import (
    ADD_CONNECTION_HINT,
    DEFAULT_REMOTE_LAUNCHER,
    DEFAULT_REMOTE_PIXI,
    DEFAULT_SSH_PORT,
    DEFAULT_USERNAME,
    LAUNCH_JOIN,
    LAUNCH_LOCAL,
    LAUNCH_QUIT,
    LAUNCH_REMOTE,
    MODE_JOIN,
    MODE_MIRROR,
    MODE_TAKEOVER,
    SAVED_CONNECTION_TRAITS,
)


def new_connection_id():
    """Return a fresh connection id; it also names the connection's key files."""
    return str(uuid.uuid4())


class RemoteConnection(HasTraits):
    """One saved portable DropBot: where it is and how to reach it."""

    #: Stable id; names the key pair under the store's ``keys/``.
    id = Str()

    #: What the card shows.
    name = Str()

    host = Str()
    port = Int(DEFAULT_SSH_PORT)
    username = Str(DEFAULT_USERNAME)

    #: The private key installed on the Pi for this connection.
    key_path = Str()

    #: SHA256 fingerprint of the host key the user confirmed when adding it.
    host_key_fingerprint = Str()

    #: The Pi's launcher checkout (``microdrop-py``) and pixi executable.
    remote_repo_dir = Str(DEFAULT_REMOTE_LAUNCHER)
    remote_pixi = Str(DEFAULT_REMOTE_PIXI)

    #: Mirror keeps the Pi's own GUI running; takeover runs it headless;
    #: join attaches to the MicroDrop already running there.
    mode = Enum(MODE_MIRROR, MODE_TAKEOVER, MODE_JOIN)

    #: Seconds since the epoch of the last launch through it; 0 is never.
    last_used = Float(0.0)

    #: Not saved: the outcome of the last check, shown on the card.
    status = Str()

    #: Not saved: True while a check of this connection runs.
    checking = Bool(False)

    connect_button = Button("Connect")
    remove_button = Button("Remove")

    #: ``user@host`` with the port when it is not the default.
    address_text = Property(Str, observe="username, host, port")

    last_used_text = Property(Str, observe="last_used")

    def _id_default(self):
        return new_connection_id()

    def _get_address_text(self):
        address = f"{self.username}@{self.host}"

        if self.port != DEFAULT_SSH_PORT:
            address = f"{address}:{self.port}"

        return address

    def _get_last_used_text(self):
        if not self.last_used:
            return "never"

        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.last_used))

    def to_dict(self):
        """Return the saved traits, for connections.json."""
        return self.trait_get(*SAVED_CONNECTION_TRAITS)

    @classmethod
    def from_dict(cls, data):
        """Build a connection from saved data, ignoring keys it does not know."""
        return cls(
            **{name: data[name] for name in SAVED_CONNECTION_TRAITS if name in data}
        )


class LaunchChoice(HasTraits):
    """Where the user chose to run MicroDrop."""

    kind = Enum(LAUNCH_QUIT, LAUNCH_LOCAL, LAUNCH_REMOTE, LAUNCH_JOIN)

    #: The portable DropBot to drive, for a remote or join launch.
    connection = Instance(RemoteConnection)


class PortalModel(HasTraits):
    """The portal window: the saved connections and the user's choice."""

    connections = List(Instance(RemoteConnection))

    #: The connection last clicked.
    selected = Instance(RemoteConnection)

    #: General status line under the cards.
    status_message = Str("Choose where to run MicroDrop.")

    #: Closing the window without a choice quits.
    choice = Instance(LaunchChoice, ())

    #: Mirrors the saved remote_portal.ini toggle.
    show_at_startup = Bool(False)

    #: True while a connection check runs; other launches wait for it.
    busy = Bool(False)

    local_button = Button("Local MicroDrop")
    add_button = Button("Add connection…")


class AddConnectionModel(HasTraits):
    """The "Add connection…" form. The key file or password that logs in to
    install the connection's own key is used once and never saved."""

    #: Generated up front: the key pair is named after it.
    connection_id = Str()

    name = Str(desc="what the card shows; the host when left empty")
    host = Str(desc="the Pi's hostname or IP address")
    port = Int(DEFAULT_SSH_PORT)
    username = Str(DEFAULT_USERNAME)

    #: Optional override of the keys tried from ~/.ssh.
    key_file = File(
        desc="a private key that already logs in to the Pi; when empty, every "
        "key in ~/.ssh is tried"
    )

    password = Password(desc="used once to install a key; never saved")
    mode = Enum(MODE_MIRROR, MODE_TAKEOVER, MODE_JOIN)

    #: True once no key on this computer logged in: the "Set up a new key"
    #: step, which shows and requires the password.
    needs_password = Bool(False)

    status = Str(ADD_CONNECTION_HINT)
    busy = Bool(False)

    add_button = Button("Add")

    #: The form is complete and no step is running.
    can_add = Property(
        Bool, observe="host, username, key_file, password, needs_password, busy"
    )

    def _connection_id_default(self):
        return new_connection_id()

    def _get_can_add(self):
        if self.busy or not (self.host and self.username):
            return False

        return bool(self.key_file or self.password or not self.needs_password)

    @observe("host, port, username")
    def _leave_password_step(self, event):
        """Another Pi or user: its keys get tried afresh."""

        if not self.needs_password:
            return

        self.needs_password = False
        self.status = ADD_CONNECTION_HINT

    def make_connection(self, key_path, host_key_fingerprint):
        """Return the connection this form describes, with its installed key."""
        return RemoteConnection(
            id=self.connection_id,
            name=self.name or self.host,
            host=self.host,
            port=self.port,
            username=self.username,
            key_path=key_path,
            host_key_fingerprint=host_key_fingerprint,
            mode=self.mode,
        )
