# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The protocol's own operator messages: one shown before a run's first step,
one after the run finishes. They live in ``RowManager.protocol_metadata``, so
they are saved with the protocol."""

# Enthought library imports.
from traits.api import HasTraits, Str

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    PROTOCOL_END_MESSAGE_KEY,
    PROTOCOL_START_MESSAGE_KEY,
)

PROTOCOL_MESSAGE_KEYS = (PROTOCOL_START_MESSAGE_KEY, PROTOCOL_END_MESSAGE_KEY)


class ProtocolMessagesModel(HasTraits):
    """The two messages while they are edited."""

    #: Shown on the warm-up screen; the run waits there for the OK.
    start_message = Str()

    #: Shown once a run has finished.
    end_message = Str()


def protocol_messages(protocol_metadata):
    """Return the ``{key: text}`` of the messages set in
    ``protocol_metadata`` (None for no metadata)."""
    metadata = protocol_metadata or {}

    return {
        key: str(metadata[key]) for key in PROTOCOL_MESSAGE_KEYS if metadata.get(key)
    }


def set_protocol_messages(manager, messages):
    """Make ``messages`` (``{key: text}``; a missing or empty one is cleared)
    the messages of ``manager``'s protocol, firing ``rows_changed`` if that
    changes them."""
    wanted = protocol_messages(messages)

    if wanted == protocol_messages(manager.protocol_metadata):
        return

    # Item writes: reassigning the dict means another protocol was loaded.
    for key in PROTOCOL_MESSAGE_KEYS:
        if key in wanted:
            manager.protocol_metadata[key] = wanted[key]
        else:
            manager.protocol_metadata.pop(key, None)

    manager.rows_changed = True
