# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The settings of how a protocol runs that are both the user's preference and
recorded in the protocol."""

# Enthought library imports.
from traits.api import Enum, HasTraits

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
)


class ProtocolRunSettings(HasTraits):
    """The settings while they are edited, each named as its preference."""

    #: When the Message column shows a step's message.
    step_message_timing = Enum(MESSAGE_BEFORE_STEP, MESSAGE_AFTER_STEP)

    #: When it shows a group's.
    group_message_timing = Enum(MESSAGE_BEFORE_GROUP, MESSAGE_AFTER_GROUP)
