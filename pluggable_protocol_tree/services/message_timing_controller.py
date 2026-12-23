# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps the Start/End message switch in step with the message timing
preferences, and sets them, for the open protocol too, when it is moved."""

# Enthought library imports.
from traits.api import Bool, HasTraits, Instance, observe

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
)
from pluggable_protocol_tree.models.protocol_messages import set_message_timings
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.preferences import ProtocolPreferences
from pluggable_protocol_tree.views.message_timing_switch import MessageTimingSwitch

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote


class MessageTimingController(HasTraits):
    #: The open protocol, which records the timing it is meant for.
    manager = Instance(RowManager)

    #: Where the timings in force are kept.
    preferences = Instance(ProtocolPreferences)

    #: The switch that shows and sets them.
    switch = Instance(MessageTimingSwitch)

    #: Off while a run or a remote screen holds the protocol.
    editable = Bool(True)

    def traits_init(self):
        self.switch.at_end_chosen.connect(self.set_at_end)

        # A joined laptop's runs follow the portable's timings, not these.
        if is_joined_remote():
            self.switch.hide()

        self._show_timing()

    def set_at_end(self, at_end):
        """Show step and group messages after them (before, when False), and
        record that as what the open protocol is meant for."""
        self.preferences.trait_set(
            step_message_timing=MESSAGE_AFTER_STEP if at_end else MESSAGE_BEFORE_STEP,
            group_message_timing=(
                MESSAGE_AFTER_GROUP if at_end else MESSAGE_BEFORE_GROUP
            ),
        )

        with self.manager.named_edit("Set Message Timing"):
            set_message_timings(self.manager, self.preferences.message_timings())

    @observe(
        "preferences:[step_message_timing, group_message_timing]",
        post_init=True,
        dispatch="ui",
    )
    def _on_timing_changed(self, event):
        self._show_timing()

    @observe("editable", dispatch="ui")
    def _on_editable_changed(self, event):
        self.switch.setEnabled(event.new)

    def _show_timing(self):
        step_timing = self.preferences.step_message_timing
        group_timing = self.preferences.group_message_timing

        self.switch.show_timing(
            at_end=step_timing == MESSAGE_AFTER_STEP,
            tooltip=(
                "When the Message column's messages show\n"
                f"Step messages: {step_timing.lower()}\n"
                f"Group messages: {group_timing.lower()}"
            ),
        )
