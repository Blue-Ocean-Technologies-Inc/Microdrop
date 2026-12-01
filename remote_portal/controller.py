# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Handlers of the portal window and its add-connection dialog.

SSH steps run on worker threads; their outcome is handed back with
``GUI.invoke_later``, so models only change on the GUI thread. The SSH module
(and with it paramiko) is imported when a step first runs, keeping the
portal itself light enough to open before the application.
"""

# Standard library imports.
import threading
import time

# Enthought library imports.
from pyface.api import GUI
from traits.api import Bool, Callable, Instance, observe
from traitsui.api import Controller

# Local imports.
from .consts import LAUNCH_JOIN, LAUNCH_LOCAL
from .models import AddConnectionModel, LaunchChoice
from .preferences import RemotePortalPreferences
from .store import ConnectionStore
from .views import add_connection_view

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def run_in_background(work, on_success, on_failure):
    """Run ``work()`` on a worker thread, then hand its result to
    ``on_success`` or its exception to ``on_failure`` on the GUI thread."""

    def target():
        try:
            result = work()

        except Exception as exc:
            from .ssh_setup import is_expected_ssh_error

            # A failure the user is told about needs no traceback; a bug does.
            logger.error(
                f"Remote portal step failed: {describe_ssh_error(exc)}",
                exc_info=not is_expected_ssh_error(exc),
            )
            GUI.invoke_later(on_failure, exc)

            return

        GUI.invoke_later(on_success, result)

    threading.Thread(target=target, daemon=True).start()


def check_connection(connection, store):
    """Check a saved connection over SSH; the portal's default checker.

    Returns True when the Pi's MicroDrop is already running.
    """
    from .ssh_setup import check_connection

    return check_connection(connection, store)


def describe_ssh_error(exc):
    """Return the user-facing text for a failed SSH step."""
    from .ssh_setup import describe_ssh_error

    return describe_ssh_error(exc)


def microdrop_not_running_message(connection):
    """Return what the user is told when a Pi has no MicroDrop to join."""
    return (
        f"MicroDrop isn't running on {connection.name} — start it on the "
        "portable, then try again."
    )


class PortalController(Controller):
    """Cards and buttons -> checks, saves and the launch choice."""

    #: Where the connections are saved.
    store = Instance(ConnectionStore, ())

    #: The portal's own preferences (remote_portal.ini).
    preferences = Instance(RemotePortalPreferences)

    #: ``checker(connection, store)`` raises when the connection cannot be
    #: used, else returns whether the Pi's MicroDrop is already running; a
    #: demo swaps in one without SSH.
    connection_checker = Callable(check_connection)

    #: Set once the window has closed; late worker results are then dropped.
    _closed = Bool(False)

    def closed(self, info, is_ok):
        """Note the window is gone, so a late check does not reuse it."""
        self._closed = True

    # --- Launch choices ------------------------------------------------------

    @observe("model:local_button")
    def _launch_locally(self, event):
        self._choose(LaunchChoice(kind=LAUNCH_LOCAL))

    @observe("model:connections:items:connect_button")
    def _check_then_launch(self, event):
        connection = event.object

        if self.model.busy:
            return

        self.model.selected = connection
        self.model.busy = True
        connection.checking = True
        connection.status = f"Checking {connection.address_text}…"

        run_in_background(
            lambda: self.connection_checker(connection, self.store),
            lambda pi_running: self._join_remote(connection, pi_running),
            lambda exc: self._show_check_failure(connection, exc),
        )

    def _join_remote(self, connection, pi_running):
        connection.checking = False
        self.model.busy = False

        if self._closed:
            return

        # Nothing to join: the portal stays open for another choice.
        if not pi_running:
            self._show_not_running(connection)

            return

        connection.status = ""
        connection.last_used = time.time()
        self.store.save(self.model.connections)

        self._choose(LaunchChoice(kind=LAUNCH_JOIN, connection=connection))

    def _show_not_running(self, connection):
        # Lazy: the styled dialogs pull in the notifications package.
        from microdrop_application.dialogs.pyface_wrapper import error

        message = microdrop_not_running_message(connection)
        logger.warning(message)
        connection.status = message

        error(self.info.ui.control, message, title="MicroDrop Not Running")

    def _show_check_failure(self, connection, exc):
        connection.checking = False
        connection.status = describe_ssh_error(exc)
        self.model.busy = False

    def _choose(self, choice):
        self.model.choice = choice

        if not self._closed:
            self.info.ui.dispose(True)

    # --- Connections ---------------------------------------------------------

    @observe("model:add_button")
    def _open_add_connection(self, event):
        dialog = AddConnectionController(
            model=AddConnectionModel(),
            store=self.store,
            on_added=self._add_connection,
        )

        dialog.edit_traits(
            view=add_connection_view, parent=self.info.ui.control, kind="livemodal"
        )

    def _add_connection(self, connection):
        self.model.connections.append(connection)
        self.store.save(self.model.connections)
        self.model.status_message = f"Added {connection.name}."

    @observe("model:connections:items:remove_button")
    def _remove_connection(self, event):
        # Lazy: the styled dialogs pull in the notifications package.
        from microdrop_application.dialogs.pyface_wrapper import YES, confirm

        connection = event.object
        answer = confirm(
            self.info.ui.control,
            f"Forget {connection.name} ({connection.address_text}) and delete "
            "its key on this computer? The key stays authorised on the Pi.",
            title="Remove Connection",
        )

        if answer != YES:
            return

        self.model.connections.remove(connection)
        self.store.forget(connection, self.model.connections)
        self.store.save(self.model.connections)
        self.model.status_message = f"Removed {connection.name}."

    @observe("model:show_at_startup")
    def _save_show_at_startup(self, event):
        if self.preferences is None:
            return

        self.preferences.show_at_startup = event.new
        self.preferences.preferences.flush()


class AddConnectionController(Controller):
    """The add-connection steps: read the host key, have the user confirm
    its fingerprint, then install a key over a one-time login with an
    existing key — or, when none logs in, with the password."""

    store = Instance(ConnectionStore)

    #: Called on the GUI thread with the new RemoteConnection.
    on_added = Callable()

    #: The host key the user is asked to confirm.
    _host_key = Instance("paramiko.pkey.PKey")

    _closed = Bool(False)

    def closed(self, info, is_ok):
        """Note the dialog is gone, so a late step does not reuse it."""
        self._closed = True

    @observe("model:add_button")
    def _fetch_host_key(self, event):
        from .ssh_setup import fetch_host_key

        form = self.model
        form.busy = True

        # The host is saved, pinned and later looked up by ssh (which
        # lowercases it) under this one spelling.
        form.host = form.host.strip().lower()

        # The password step follows a confirmed host key; leaving the step
        # (another host or port) clears needs_password, so it is read again.
        if form.needs_password and self._host_key is not None:
            self._install_with_confirmed_host_key()

            return

        form.status = f"Contacting {form.host}…"

        run_in_background(
            lambda: fetch_host_key(form.host, form.port),
            self._confirm_host_key,
            self._show_failure,
        )

    @observe("model:retry_keys_button")
    def _retry_keys(self, event):
        """Log in with this computer's keys again, against the host key
        already confirmed: the password step follows only a confirmed one."""
        form = self.model
        form.needs_password = False
        form.busy = True

        self._install_with_confirmed_host_key()

    def _confirm_host_key(self, host_key):
        from microdrop_application.dialogs.pyface_wrapper import YES, confirm

        from .ssh_setup import host_key_fingerprint

        form = self.model

        if self._closed:
            return

        fingerprint = host_key_fingerprint(host_key)
        pinned = self.store.pinned_host_key(form.host, form.port)
        changed = pinned is not None and pinned[1] != host_key.get_base64()
        warning = (
            "WARNING: this is NOT the key saved for this host earlier. Trust it "
            "only if the Pi was reinstalled.\n\n"
            if changed
            else ""
        )

        answer = confirm(
            self.info.ui.control,
            f"{warning}{form.host} presents this {host_key.get_name()} host key:\n\n"
            f"{fingerprint}\n\nOn the Pi, `ssh-keygen -lf "
            "/etc/ssh/ssh_host_ed25519_key.pub` (or the matching key type) prints "
            "the same fingerprint. Trust it?",
            title="Confirm Host Key",
        )

        if answer != YES:
            form.busy = False
            form.status = "Not added: the host key was not trusted."

            return

        self._host_key = host_key
        self._install_with_confirmed_host_key()

    def _install_with_confirmed_host_key(self):
        self.model.status = "Logging in to the Pi and installing a key…"

        run_in_background(self._install_and_check, self._finish, self._show_failure)

    def _install_and_check(self):
        """Worker: install the key, then prove it works. Returns the key path."""
        from .ssh_setup import check_connection, install_key

        form = self.model
        key_path = install_key(form, self._host_key, self.store)
        connection = form.make_connection(key_path, "")

        # The Pi's own MicroDrop may well be running now; that only matters
        # when a session starts.
        check_connection(connection, self.store, probe_redis_port=False)

        return key_path

    def _finish(self, key_path):
        from .ssh_setup import host_key_fingerprint

        form = self.model
        form.password = ""
        form.busy = False

        # Cancelled while the key was being installed: nothing is added.
        if self._closed:
            logger.info(f"Adding {form.host} was cancelled; its new key is deleted")
            self._delete_generated_key_pair()

            return

        connection = form.make_connection(
            key_path, host_key_fingerprint(self._host_key)
        )

        self.on_added(connection)
        self.info.ui.dispose(True)

    def _show_failure(self, exc):
        from .ssh_setup import PasswordNeeded

        form = self.model
        form.busy = False
        form.status = describe_ssh_error(exc)

        # A key pair made before the failure belongs to no connection.
        self._delete_generated_key_pair()

        # No key on this computer logs in: the "Set up a new key" step.
        if isinstance(exc, PasswordNeeded):
            form.needs_password = True

    def _delete_generated_key_pair(self):
        """Delete the key pair this form generated, named by its connection id,
        as generate_ssh_keypair names it."""
        private_key = self.store.keys_dir / self.model.connection_id

        for path in (private_key, private_key.with_suffix(".pub")):
            try:
                path.unlink(missing_ok=True)

            except OSError:
                logger.warning(f"Could not delete {path}", exc_info=True)
