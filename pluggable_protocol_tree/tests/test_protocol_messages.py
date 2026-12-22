# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the protocol's own messages: storage, unsaved-changes tracking,
undo and the mirror's snapshot."""

# Standard library imports.
import json

# Microdrop package imports.
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.consts import (
    ELECTRODE_TO_CHANNEL_KEY,
    PROTOCOL_END_MESSAGE_KEY,
    PROTOCOL_START_MESSAGE_KEY,
)
from pluggable_protocol_tree.models.protocol_messages import (
    protocol_messages,
    set_protocol_messages,
)
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.protocol_history import (
    ProtocolHistory,
    snapshot_protocol,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)

START = {PROTOCOL_START_MESSAGE_KEY: "Load the chip"}


def _manager():
    manager = RowManager(columns=[make_name_column()])
    manager.add_step()
    manager.protocol_metadata[ELECTRODE_TO_CHANNEL_KEY] = {"e0": 0}

    return manager


def test_messages_are_saved_with_the_protocol():
    manager = _manager()
    set_protocol_messages(manager, {**START, PROTOCOL_END_MESSAGE_KEY: ""})

    loaded = RowManager.from_json(manager.to_json(), columns=[make_name_column()])

    assert protocol_messages(loaded.protocol_metadata) == START


def test_clearing_a_message_keeps_the_other_metadata():
    manager = _manager()
    set_protocol_messages(manager, START)
    set_protocol_messages(manager, {})

    assert dict(manager.protocol_metadata) == {ELECTRODE_TO_CHANNEL_KEY: {"e0": 0}}


def test_rows_changed_fires_only_for_a_real_change():
    manager = _manager()
    fired = []
    manager.observe(lambda event: fired.append(True), "rows_changed")

    set_protocol_messages(manager, START)
    set_protocol_messages(manager, START)

    assert fired == [True]


def test_a_changed_message_marks_the_protocol_modified_until_it_is_reverted():
    manager = _manager()
    tracker = PluggableProtocolStateTracker()
    tracker.reseed_baseline(manager)
    manager.observe(lambda event: tracker.on_structure_changed(manager), "rows_changed")

    set_protocol_messages(manager, START)
    assert tracker.is_modified

    set_protocol_messages(manager, {})
    assert not tracker.is_modified


def test_message_edits_undo_and_redo():
    manager = _manager()
    history = ProtocolHistory(
        manager=manager, protocol_state_tracker=PluggableProtocolStateTracker()
    )

    with manager.named_edit("Edit Protocol Messages"):
        set_protocol_messages(manager, START)

    assert history.undo_name == "Edit Protocol Messages"

    history.undo()
    assert protocol_messages(manager.protocol_metadata) == {}

    history.redo()
    assert protocol_messages(manager.protocol_metadata) == START


def test_snapshot_carries_the_messages_but_not_the_channel_map():
    manager = _manager()
    assert "protocol_metadata" not in json.loads(snapshot_protocol(manager))

    set_protocol_messages(manager, START)
    assert json.loads(snapshot_protocol(manager))["protocol_metadata"] == START
