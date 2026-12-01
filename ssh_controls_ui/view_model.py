# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import json
import os

# Enthought library imports.
from pyface.qt.QtCore import QObject, Signal, Slot
from traits.api import HasTraits, Instance

# Microdrop package imports.
from ssh_controls.consts import GENERATE_KEYPAIR, KEY_UPLOAD

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

# Local imports.
from .model import SSHControlModel
from .preferences import SSHControlPreferences
from .replies import own_reply


class SSHControlViewModelSignals(QObject):
    """
    The ViewModel. It owns the Model and mediates between the
    View (GUI) and the Controller (worker).
    """

    # --- Signals for the View (UI Updates) ---
    key_gen_status_text_changed = Signal(str)
    key_upload_status_text_changed = Signal(str)
    show_message_box = Signal(str, str, str)  # type, title, text
    enable_gen_button = Signal(bool)
    enable_upload_button = Signal(bool)


class SSHControlViewModel(HasTraits):
    """
    The ViewModel. Owns the transient Model (password, generated-key)
    and the persisted SSHControlPreferences helper. Mediates between
    the View (GUI) and the Dramatiq controller.

    The Model retains mirror fields (host/port/username/key_name) so
    any consumer holding the model sees current values; the Prefs
    helper is the canonical persisted store. Data-binding slots write
    to both in lockstep, and the ViewModel initialises the model from
    prefs at construction time.
    """

    model = Instance(SSHControlModel)
    prefs = Instance(SSHControlPreferences)
    view_signals = Instance(SSHControlViewModelSignals)
    name = "SSH Control View Model"

    def traits_init(self):
        # Seed the transient model from persisted prefs so any consumer
        # that reads model.host etc. gets the right value out of the gate.
        if self.model is not None and self.prefs is not None:
            self.model.host = self.prefs.host
            self.model.port = self.prefs.port
            self.model.username = self.prefs.username
            self.model.key_name = self.prefs.key_name

    # --- Slots for the View (User Commands) ---
    @Slot()
    def generate_key_command(self):
        """Called when user clicks 'Generate Key' button."""
        if not self.prefs.key_name:
            self.view_signals.show_message_box.emit(
                "error", "Error", "Key Name cannot be empty."
            )
            return

        self.view_signals.enable_gen_button.emit(False)
        self.view_signals.key_gen_status_text_changed.emit(
            "Starting key generation/reading..."
        )
        ssh_dir = os.path.expanduser("~/.ssh")

        message = json.dumps(
            {
                "key_name": self.prefs.key_name,
                "ssh_dir": ssh_dir,
                "origin": SESSION_LISTENER_QUEUE,
            }
        )
        publish_message(message, GENERATE_KEYPAIR)

    @Slot()
    def upload_key_command(self):
        """Called when user clicks 'Upload Key' button."""
        self.view_signals.enable_upload_button.emit(False)
        self.view_signals.key_upload_status_text_changed.emit("Starting key upload...")

        if not self.model.generated_pub_key:
            self.view_signals.show_message_box.emit(
                "error",
                "Error",
                "No key has been generated or read yet. Click 'Generate Key' first.",
            )
            self.view_signals.enable_upload_button.emit(True)
            return

        if not all(
            [self.prefs.host, self.prefs.port, self.prefs.username, self.model.password]
        ):
            self.view_signals.show_message_box.emit(
                "error", "Error", "All connection fields are required."
            )
            self.view_signals.enable_upload_button.emit(True)
            return

        # Pass a copy of the config to the controller
        config = {
            "host": self.prefs.host,
            "port": self.prefs.port,
            "username": self.prefs.username,
            "password": self.model.password,
            "generated_pub_key": self.model.generated_pub_key,
            "origin": SESSION_LISTENER_QUEUE,
        }
        publish_message(json.dumps(config), KEY_UPLOAD)

    # --- Slots for the View (Data Binding) ---
    #
    # Persisted fields: write to BOTH the model (mirror) and the prefs
    # (canonical / persisted). The prefs write-through is what causes
    # apptools.preferences to save the value to ETSConfig.
    @Slot(str)
    def set_host(self, text):
        self.model.host = text
        self.prefs.host = text

    @Slot(str)
    def set_port_str(self, text):
        try:
            port = int(text)
        except ValueError:
            self.view_signals.show_message_box.emit(
                "error", "Error", "Port must be an integer."
            )
            if not text:
                self.model.port = 0
                self.prefs.port = 0
            return
        self.model.port = port
        self.prefs.port = port

    @Slot(str)
    def set_username(self, text):
        self.model.username = text
        self.prefs.username = text

    @Slot(str)
    def set_password(self, text):
        # Session-only: stays on the model by design (security)
        self.model.password = text

    @Slot(str)
    def set_key_name(self, text):
        clean = text.strip()
        self.model.key_name = clean
        self.prefs.key_name = clean

    # --- Slots for the Dramatiq Controller (Results) ---

    ###################### Key Gen Service ######################
    def _on_ssh_keygen_success_triggered(self, message):
        reply = own_reply(message)

        if reply is None:
            return

        pub_path = reply.get("pub_key_path")
        priv_path = reply.get("priv_key_path")
        self.model.generated_pub_key = reply.get("pub_key_data")
        self.model.generated_pub_key_path = pub_path

        self.view_signals.key_gen_status_text_changed.emit(
            f"Success! Using key from:\n{pub_path}\nPrivate key at:\n{priv_path}"
        )
        self.view_signals.key_upload_status_text_changed.emit(
            "Ready to upload generated/found key."
        )
        self.view_signals.enable_gen_button.emit(True)

    def _on_ssh_keygen_error_triggered(self, message):
        reply = own_reply(message)

        if reply is None:
            return

        title, text = reply.get("title"), reply.get("text")
        self.view_signals.key_gen_status_text_changed.emit(f"Error: {text}")
        self.view_signals.show_message_box.emit("error", title, text)
        self.view_signals.enable_gen_button.emit(True)

    def _on_ssh_keygen_warning_triggered(self, message):
        reply = own_reply(message)

        if reply is None:
            return

        title, text = reply.get("title"), reply.get("text")
        self.view_signals.show_message_box.emit("warning", title, text)

    ##################### Key Upload Service #########################
    def _on_ssh_key_upload_success_triggered(self, message):
        reply = own_reply(message)

        if reply is None:
            return

        text = reply.get("text", "")
        self.view_signals.key_upload_status_text_changed.emit(f"Success: {text}")
        self.view_signals.show_message_box.emit("info", "Success", text)
        self.view_signals.enable_upload_button.emit(True)

    def _on_ssh_key_upload_error_triggered(self, message):
        reply = own_reply(message)

        if reply is None:
            return

        text = reply.get("text", "")
        self.view_signals.key_upload_status_text_changed.emit(f"Error: {text}")
        self.view_signals.show_message_box.emit("error", "Key Upload Error", text)
        self.view_signals.enable_upload_button.emit(True)
