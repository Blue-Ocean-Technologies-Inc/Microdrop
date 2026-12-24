# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps the protocol-messages button in step with the protocol, and edits the
messages when it is pressed."""

# Enthought library imports.
from pyface.qt import QtWidgets
from traits.api import Bool, HasTraits, Instance, observe

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    PROTOCOL_END_MESSAGE_KEY,
    PROTOCOL_START_MESSAGE_KEY,
)
from pluggable_protocol_tree.models.protocol_messages import (
    ProtocolMessagesModel,
    protocol_messages,
    set_protocol_messages,
)
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.views.protocol_dialog_button import PaneDialogHandler
from pluggable_protocol_tree.views.protocol_messages_view import (
    ProtocolMessagesButton,
    protocol_messages_view,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ProtocolMessagesController(HasTraits):
    #: The protocol whose messages these are.
    manager = Instance(RowManager)

    #: The glyph that shows and opens them.
    button = Instance(ProtocolMessagesButton)

    #: The protocol pane; the dialog opens over it.
    pane = Instance(QtWidgets.QWidget)

    #: Off while a run or a remote screen holds the protocol.
    editable = Bool(True)

    def traits_init(self):
        self.button.clicked.connect(self.edit_messages)
        self._show_messages()

    def edit_messages(self):
        """Edit the messages in a dialog; Cancel leaves them as they were."""
        messages = protocol_messages(self.manager.protocol_metadata)
        model = ProtocolMessagesModel(
            start_message=messages.get(PROTOCOL_START_MESSAGE_KEY, ""),
            end_message=messages.get(PROTOCOL_END_MESSAGE_KEY, ""),
        )
        ui = model.edit_traits(
            view=protocol_messages_view,
            parent=self.pane.window(),
            handler=PaneDialogHandler(pane=self.pane),
        )

        if not ui.result:
            return

        # A joined portable can start a run while the dialog is open.
        if not self.editable:
            logger.warning("Protocol messages not changed: the protocol is locked")

            return

        with self.manager.named_edit("Edit Protocol Messages"):
            set_protocol_messages(
                self.manager,
                {
                    PROTOCOL_START_MESSAGE_KEY: model.start_message.strip(),
                    PROTOCOL_END_MESSAGE_KEY: model.end_message.strip(),
                },
            )

    @observe("manager:rows_changed", dispatch="ui")
    def _on_protocol_changed(self, event):
        self._show_messages()

    @observe("editable", dispatch="ui")
    def _on_editable_changed(self, event):
        self.button.setEnabled(event.new)

    def _show_messages(self):
        self.button.show_messages(protocol_messages(self.manager.protocol_metadata))
