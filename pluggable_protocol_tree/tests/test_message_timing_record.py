# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the recorded message timings and the pre-flight warning that this
computer shows a protocol's messages at another time."""

# Standard library imports.
import json

# Third-party imports.
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from pluggable_protocol_tree.builtins import message_prompt_column
from pluggable_protocol_tree.builtins.message_prompt_column import (
    MsgPromptColumnHandler,
    make_message_prompt_column,
)
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.consts import (
    GROUP_MESSAGE_TIMING_KEY,
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
    MESSAGE_TIMINGS_KEY,
    STEP_MESSAGE_TIMING_KEY,
)
from pluggable_protocol_tree.models.protocol_messages import record_message_timings
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.preflight.models import PreflightContext
from pluggable_protocol_tree.services.preferences import (
    MessageTimingsPublisher,
    ProtocolPreferences,
)
from pluggable_protocol_tree.services.protocol_history import (
    ProtocolHistory,
    apply_protocol_change,
    snapshot_protocol,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)


class _Editor:
    """A one-step protocol wired as the pane wires it."""

    def __init__(self, step_timing):
        self.preferences = ProtocolPreferences(preferences=Preferences())
        self.preferences.step_message_timing = step_timing
        self.columns = [make_name_column(), make_message_prompt_column()]
        self.manager = RowManager(columns=self.columns)
        self.path = self.manager.add_step()
        self.tracker = PluggableProtocolStateTracker()
        self.history = ProtocolHistory(
            manager=self.manager,
            protocol_state_tracker=self.tracker,
            before_record=lambda: record_message_timings(
                self.manager,
                self.preferences.step_message_timing,
                self.preferences.group_message_timing,
            ),
        )

    def write(self, message):
        self.manager.set_value(self.path, "message_prompt", message)

    @property
    def recorded(self):
        return self.manager.protocol_metadata.get(STEP_MESSAGE_TIMING_KEY)


def test_the_first_message_records_the_timing_and_later_ones_keep_it():
    editor = _Editor(MESSAGE_AFTER_STEP)
    assert editor.recorded is None

    editor.write("Add buffer")
    assert editor.recorded == MESSAGE_AFTER_STEP

    editor.preferences.step_message_timing = MESSAGE_BEFORE_STEP
    editor.write("Add more buffer")
    assert editor.recorded == MESSAGE_AFTER_STEP

    editor.write("")
    editor.write("Add buffer")
    assert editor.recorded == MESSAGE_BEFORE_STEP


def test_undo_and_redo_bring_the_record_of_the_edit():
    editor = _Editor(MESSAGE_AFTER_STEP)
    editor.write("Add buffer")
    editor.preferences.step_message_timing = MESSAGE_BEFORE_STEP

    editor.history.undo()
    assert editor.recorded is None

    editor.history.redo()
    assert editor.recorded == MESSAGE_AFTER_STEP


def test_undo_keeps_the_timing_of_a_message_added_during_a_run():
    editor = _Editor(MESSAGE_AFTER_STEP)
    second = editor.manager.add_step()
    editor.write("Add buffer")

    editor.tracker.is_active = True
    editor.manager.set_value(second, "message_prompt", "Check the droplet")
    editor.tracker.is_active = False
    editor.history.undo()

    assert editor.manager.get_row(editor.path).message_prompt == ""
    assert editor.recorded == MESSAGE_AFTER_STEP


def test_a_received_protocol_without_a_record_does_not_get_the_old_ones():
    editor = _Editor(MESSAGE_AFTER_STEP)
    editor.write("Add buffer")
    source = json.loads(snapshot_protocol(editor.manager))
    target = json.loads(snapshot_protocol(editor.manager))
    target.pop("protocol_metadata")
    column = target["fields"].index("message_prompt")
    target["rows"][0][column] = "Another protocol's message"

    with editor.history.external_change():
        apply_protocol_change(editor.manager, source, target)

    assert editor.recorded is None


def test_a_first_message_added_during_a_run_is_recorded_at_once():
    editor = _Editor(MESSAGE_AFTER_STEP)
    editor.tracker.is_active = True

    editor.write("Add buffer")

    assert editor.recorded == MESSAGE_AFTER_STEP


def test_a_file_without_a_record_was_written_for_before():
    source = _Editor(MESSAGE_AFTER_STEP)
    source.write("Add buffer")
    data = source.manager.to_json()
    data["protocol_metadata"].pop(STEP_MESSAGE_TIMING_KEY)

    editor = _Editor(MESSAGE_AFTER_STEP)
    editor.manager.set_state_from_json(data, columns=editor.columns)

    assert editor.recorded == MESSAGE_BEFORE_STEP


def _timing_checks(handler, metadata, step_message="", group_message=""):
    context = PreflightContext(
        steps=[{"path": (0, 0), "message_prompt": step_message}],
        run_paths=[(0, 0)],
        groups=[{"path": (0,), "message_prompt": group_message}],
        protocol_metadata=metadata,
    )

    return handler.preflight_checks(context)


@pytest.fixture
def handler():
    return MsgPromptColumnHandler(
        preferences=ProtocolPreferences(preferences=Preferences())
    )


def test_a_mismatch_warns_with_both_timings(handler):
    metadata = {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP,
        GROUP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_GROUP,
    }
    checks = _timing_checks(handler, metadata, "Add buffer", "Load the chip")

    assert [check.result.status for check in checks] == ["warn", "warn"]
    assert [check.result.detail for check in checks] == ["meant after"] * 2
    assert [check.result.problem for check in checks] == [
        "Shows before step",
        "Shows before group",
    ]
    assert "after the step" in checks[0].result.tooltip
    assert "after the group" in checks[1].result.tooltip


def test_a_match_passes_and_a_run_without_messages_has_no_check(handler):
    metadata = {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP,
        GROUP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_GROUP,
    }
    checks = _timing_checks(handler, metadata, step_message="Add buffer")

    assert [check.result.status for check in checks] == ["pass"]


@pytest.mark.parametrize(
    "app_globals, status, problem",
    [
        (
            {MESSAGE_TIMINGS_KEY: {STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP}},
            "pass",
            "",
        ),
        (
            {MESSAGE_TIMINGS_KEY: {STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP}},
            "warn",
            "Shows before step",
        ),
        ({}, "warn", "Step message"),
    ],
)
def test_a_joined_laptop_judges_by_the_portables_timings(
    monkeypatch, handler, app_globals, status, problem
):
    monkeypatch.setattr(message_prompt_column, "is_joined_remote", lambda: True)
    monkeypatch.setattr(
        message_prompt_column,
        "get_microdrop_redis_globals_manager",
        lambda: app_globals,
    )
    metadata = {STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP}

    (check,) = _timing_checks(handler, metadata, step_message="Add buffer")

    assert (check.result.status, check.result.problem) == (status, problem)


def test_unreadable_portable_timings_still_warn(monkeypatch, handler):
    def unreachable():
        raise RedisConnectionError("Redis unreachable")

    monkeypatch.setattr(message_prompt_column, "is_joined_remote", lambda: True)
    monkeypatch.setattr(
        message_prompt_column, "get_microdrop_redis_globals_manager", unreachable
    )
    metadata = {STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP}

    (check,) = _timing_checks(handler, metadata, step_message="Add buffer")

    assert check.result.status == "warn"


def test_the_timings_are_published_when_they_change():
    app_globals = {}
    preferences = ProtocolPreferences(preferences=Preferences())
    publisher = MessageTimingsPublisher(
        preferences=preferences, app_globals=app_globals
    )
    publisher.publish()
    publisher.preferences.step_message_timing = MESSAGE_AFTER_STEP

    assert app_globals[MESSAGE_TIMINGS_KEY] == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP,
        GROUP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_GROUP,
    }
