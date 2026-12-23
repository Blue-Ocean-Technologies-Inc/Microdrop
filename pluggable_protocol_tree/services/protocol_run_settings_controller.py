# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Edits the protocol run settings when their button is pressed: they become
the user's preferences and what the open protocol is meant for."""

# Enthought library imports.
from pyface.qt import QtWidgets
from traits.api import Bool, HasTraits, Instance, observe

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    GROUP_MESSAGE_TIMING_KEY,
    STEP_MESSAGE_TIMING_KEY,
)
from pluggable_protocol_tree.models.protocol_messages import set_message_timings
from pluggable_protocol_tree.models.protocol_run_settings import ProtocolRunSettings
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.preferences import ProtocolPreferences
from pluggable_protocol_tree.views.protocol_dialog_button import PaneDialogHandler
from pluggable_protocol_tree.views.protocol_run_settings_view import (
    ProtocolRunSettingsButton,
    protocol_run_settings_view,
)

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ProtocolRunSettingsController(HasTraits):
    #: The open protocol, which records the settings it is meant for.
    manager = Instance(RowManager)

    #: Where the settings in force are kept.
    preferences = Instance(ProtocolPreferences)

    #: The gear that shows and opens them.
    button = Instance(ProtocolRunSettingsButton)

    #: The protocol pane; the dialog opens over it.
    pane = Instance(QtWidgets.QWidget)

    #: Off while a run or a remote screen holds the protocol.
    editable = Bool(True)

    def traits_init(self):
        self.button.clicked.connect(self.edit_settings)

        # A joined laptop's runs follow the portable's settings, not these.
        if is_joined_remote():
            self.button.hide()

        self._show_settings()

    def edit_settings(self):
        """Edit the settings in a dialog; Cancel leaves them as they were."""
        settings = ProtocolRunSettings(**self.preferences.message_timings())
        ui = settings.edit_traits(
            view=protocol_run_settings_view,
            parent=self.pane.window(),
            handler=PaneDialogHandler(pane=self.pane),
        )

        if not ui.result:
            return

        # A joined laptop can start a run while the dialog is open.
        if not self.editable:
            logger.warning("Protocol run settings not changed: the protocol is locked")

            return

        timings = settings.trait_get(STEP_MESSAGE_TIMING_KEY, GROUP_MESSAGE_TIMING_KEY)
        self.preferences.trait_set(**timings)

        with self.manager.named_edit("Edit Protocol Run Settings"):
            set_message_timings(self.manager, timings)

    @observe(
        "preferences:[step_message_timing, group_message_timing]",
        post_init=True,
        dispatch="ui",
    )
    def _on_settings_changed(self, event):
        self._show_settings()

    @observe("editable", dispatch="ui")
    def _on_editable_changed(self, event):
        self.button.setEnabled(event.new)

    def _show_settings(self):
        self.button.show_settings(**self.preferences.message_timings())
