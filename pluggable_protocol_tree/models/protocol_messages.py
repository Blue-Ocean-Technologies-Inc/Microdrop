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
they are saved with the protocol. Beside them it records when the messages in
its Message column were meant to show, which each computer's preferences
decide."""

# Enthought library imports.
from traits.api import HasTraits, Str

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    GROUP_MESSAGE_TIMING_KEY,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
    PROTOCOL_END_MESSAGE_KEY,
    PROTOCOL_START_MESSAGE_KEY,
    STEP_MESSAGE_TIMING_KEY,
)
from pluggable_protocol_tree.models.row import GroupRow

PROTOCOL_MESSAGE_KEYS = (PROTOCOL_START_MESSAGE_KEY, PROTOCOL_END_MESSAGE_KEY)

#: Everything about messages in the metadata: what an undo, the unsaved-changes
#: tracking and a joined computer's copy cover.
MESSAGE_METADATA_KEYS = (
    *PROTOCOL_MESSAGE_KEYS,
    STEP_MESSAGE_TIMING_KEY,
    GROUP_MESSAGE_TIMING_KEY,
)


class ProtocolMessagesModel(HasTraits):
    """The two messages while they are edited."""

    #: Shown on the warm-up screen; the run waits there for the OK.
    start_message = Str()

    #: Shown once a run has finished.
    end_message = Str()


def protocol_messages(protocol_metadata, keys=PROTOCOL_MESSAGE_KEYS):
    """Return the ``{key: text}`` of the messages set in
    ``protocol_metadata`` (None for no metadata); with
    ``MESSAGE_METADATA_KEYS``, of the recorded timings too."""
    metadata = protocol_metadata or {}

    return {key: str(metadata[key]) for key in keys if metadata.get(key)}


def set_protocol_messages(manager, messages, keys=PROTOCOL_MESSAGE_KEYS):
    """Make ``messages`` (``{key: text}``; a missing or empty one of ``keys``
    is cleared) the messages of ``manager``'s protocol, firing
    ``rows_changed`` if that changes them."""
    wanted = protocol_messages(messages, keys)

    if wanted == protocol_messages(manager.protocol_metadata, keys):
        return

    # Item writes: reassigning the dict means another protocol was loaded.
    for key in keys:
        if key in wanted:
            manager.protocol_metadata[key] = wanted[key]
        else:
            manager.protocol_metadata.pop(key, None)

    manager.rows_changed = True


def needed_timing_keys(rows):
    """The timing keys of the kinds of row (step, group) with a message."""
    return {
        GROUP_MESSAGE_TIMING_KEY
        if isinstance(row, GroupRow)
        else STEP_MESSAGE_TIMING_KEY
        for row in rows
        if getattr(row, "message_prompt", "")
    }


def record_message_timings(manager, step_timing, group_timing):
    """Record when ``manager``'s step and group messages are meant to show:
    the timing given here for a kind that has messages but no record yet. A
    kind without messages loses its record. Return whether anything changed.

    Fires nothing: this follows an edit that already did, and
    ``rows_changed`` would reset the grid under the user's cursor."""
    metadata = manager.protocol_metadata
    before = protocol_messages(metadata, MESSAGE_METADATA_KEYS)
    needed = needed_timing_keys(manager.iter_all_rows())

    for key, timing in (
        (STEP_MESSAGE_TIMING_KEY, step_timing),
        (GROUP_MESSAGE_TIMING_KEY, group_timing),
    ):
        if key not in needed:
            metadata.pop(key, None)
        elif not metadata.get(key):
            metadata[key] = timing

    return protocol_messages(metadata, MESSAGE_METADATA_KEYS) != before


def set_message_timings(manager, timings):
    """Make ``timings`` (``{key: timing}``) what ``manager``'s messages are
    meant for, whatever was recorded; a kind of row without messages gets no
    record."""
    needed = needed_timing_keys(manager.iter_all_rows())
    set_protocol_messages(
        manager,
        {key: timing for key, timing in timings.items() if key in needed},
        keys=(STEP_MESSAGE_TIMING_KEY, GROUP_MESSAGE_TIMING_KEY),
    )


def record_timings_of_loaded_messages(manager):
    """Record the timings of a protocol just loaded where its file has none:
    it is from before they were a choice, when messages showed first."""
    record_message_timings(manager, MESSAGE_BEFORE_STEP, MESSAGE_BEFORE_GROUP)
