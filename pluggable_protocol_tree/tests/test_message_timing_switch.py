# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the Start/End message switch: what moving it sets, and what it
shows."""

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences
from pyface.qt import QtWidgets

# Microdrop package imports.
from pluggable_protocol_tree.builtins.message_prompt_column import (
    make_message_prompt_column,
)
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.consts import (
    GROUP_MESSAGE_TIMING_KEY,
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
    STEP_MESSAGE_TIMING_KEY,
)
from pluggable_protocol_tree.models.protocol_messages import record_message_timings
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services import message_timing_controller
from pluggable_protocol_tree.services.message_timing_controller import (
    MessageTimingController,
)
from pluggable_protocol_tree.services.preferences import ProtocolPreferences
from pluggable_protocol_tree.services.protocol_history import ProtocolHistory
from pluggable_protocol_tree.views.message_timing_switch import MessageTimingSwitch


@pytest.fixture
def controller(qapp):
    """The switch over a one-step protocol without messages."""
    manager = RowManager(columns=[make_name_column(), make_message_prompt_column()])
    manager.add_step()

    return MessageTimingController(
        manager=manager,
        preferences=ProtocolPreferences(preferences=Preferences()),
        switch=MessageTimingSwitch(),
    )


def _write_step_message(controller):
    manager = controller.manager
    manager.set_value((0,), "message_prompt", "Add buffer")
    record_message_timings(manager, MESSAGE_BEFORE_STEP, MESSAGE_BEFORE_GROUP)


def test_moving_the_switch_sets_both_preferences_and_the_record(controller):
    _write_step_message(controller)
    controller.switch.slider.click()

    assert controller.preferences.message_timings() == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP,
        GROUP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_GROUP,
    }
    # No group has a message, so no group timing is recorded.
    assert controller.manager.protocol_metadata == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP
    }

    controller.switch.slider.click()

    assert controller.preferences.message_timings() == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP,
        GROUP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_GROUP,
    }
    assert controller.manager.protocol_metadata == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP
    }


def test_a_protocol_without_messages_records_nothing(controller):
    controller.switch.slider.click()

    assert controller.preferences.step_message_timing == MESSAGE_AFTER_STEP
    assert controller.manager.protocol_metadata == {}


def test_undo_restores_the_record_and_leaves_the_preference(controller):
    _write_step_message(controller)
    history = ProtocolHistory(manager=controller.manager)

    controller.switch.slider.click()
    assert history.undo_name == "Set Message Timing"

    history.undo()

    assert controller.manager.protocol_metadata == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP
    }
    assert controller.preferences.step_message_timing == MESSAGE_AFTER_STEP


def test_the_switch_follows_the_step_preference(controller):
    _write_step_message(controller)
    controller.preferences.step_message_timing = MESSAGE_AFTER_STEP

    # Shown only: neither the group preference nor the record is touched.
    assert controller.switch.slider.isChecked()
    assert "Group messages: before the group" in controller.switch.toolTip()
    assert controller.preferences.group_message_timing == MESSAGE_BEFORE_GROUP
    assert controller.manager.protocol_metadata == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP
    }


def test_a_locked_protocol_disables_the_switch(controller):
    controller.editable = False
    controller.switch.slider.click()

    assert controller.preferences.step_message_timing == MESSAGE_BEFORE_STEP


def test_only_a_joined_laptop_hides_the_switch(controller, monkeypatch):
    monkeypatch.setattr(message_timing_controller, "is_joined_remote", lambda: True)
    joined = MessageTimingController(
        manager=controller.manager,
        preferences=controller.preferences,
        switch=MessageTimingSwitch(),
    )
    row = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(row)
    layout.addWidget(controller.switch)
    layout.addWidget(joined.switch)
    QtWidgets.QApplication.processEvents()

    assert controller.switch.isVisibleTo(row)
    assert not joined.switch.isVisibleTo(row)
