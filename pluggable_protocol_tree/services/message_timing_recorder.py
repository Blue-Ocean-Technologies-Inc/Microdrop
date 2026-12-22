# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Records in the protocol when its step and group messages are meant to show,
so the pre-flight check can warn on a computer set to show them otherwise."""

# Enthought library imports.
from traits.api import HasTraits, Instance, observe

# Microdrop package imports.
from pluggable_protocol_tree.consts import MESSAGE_BEFORE_GROUP, MESSAGE_BEFORE_STEP
from pluggable_protocol_tree.models.protocol_messages import record_message_timings
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.preferences import ProtocolPreferences


class MessageTimingRecorder(HasTraits):
    #: The protocol the timings are recorded in.
    manager = Instance(RowManager)

    #: This computer's timings, which a protocol gets with its first message.
    preferences = Instance(ProtocolPreferences)

    def record_edit(self):
        """Record the timings after an edit of this user's (not an undo or a
        joined computer's, which bring their own); return whether they
        changed."""
        return record_message_timings(
            self.manager,
            self.preferences.step_message_timing,
            self.preferences.group_message_timing,
        )

    @observe("manager:protocol_metadata")
    def _on_protocol_loaded(self, event):
        # A file without a record is from before the timing was a choice, when
        # messages showed first.
        record_message_timings(self.manager, MESSAGE_BEFORE_STEP, MESSAGE_BEFORE_GROUP)
