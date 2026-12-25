# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the protocol run settings gear: what its dialog sets, and what the
gear shows."""

# Standard library imports.
import types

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
from pluggable_protocol_tree.models.protocol_run_settings import ProtocolRunSettings
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services import protocol_run_settings_controller
from pluggable_protocol_tree.services.preferences import ProtocolPreferences
from pluggable_protocol_tree.services.protocol_history import ProtocolHistory
from pluggable_protocol_tree.services.protocol_run_settings_controller import (
    ProtocolRunSettingsController,
)
from pluggable_protocol_tree.views.protocol_run_settings_view import (
    ProtocolRunSettingsButton,
)

BEFORE = {
    STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP,
    GROUP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_GROUP,
}
AFTER = {
    STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP,
    GROUP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_GROUP,
}


@pytest.fixture
def controller(qapp):
    """The gear over a protocol whose only message is a step's."""
    manager = RowManager(columns=[make_name_column(), make_message_prompt_column()])
    manager.add_step()
    manager.set_value((0,), "message_prompt", "Add buffer")
    record_message_timings(manager, MESSAGE_BEFORE_STEP, MESSAGE_BEFORE_GROUP)

    return ProtocolRunSettingsController(
        manager=manager,
        preferences=ProtocolPreferences(preferences=Preferences()),
        button=ProtocolRunSettingsButton(),
        pane=QtWidgets.QWidget(),
    )


@pytest.fixture
def answer(monkeypatch):
    """Answer the dialog with the given settings, and OK or Cancel."""

    def _answer(settings, ok=True, while_open=lambda: None):
        def _edit_traits(model, **kwargs):
            model.trait_set(**settings)
            while_open()

            return types.SimpleNamespace(result=ok)

        monkeypatch.setattr(ProtocolRunSettings, "edit_traits", _edit_traits)

    return _answer


def test_ok_sets_the_preferences_and_the_record(controller, answer):
    answer(AFTER)
    controller.button.click()

    assert controller.preferences.message_timings() == AFTER
    # No group has a message, so no group timing is recorded.
    assert controller.manager.protocol_metadata == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_AFTER_STEP
    }


def test_cancel_changes_nothing(controller, answer):
    answer(AFTER, ok=False)
    controller.button.click()

    assert controller.preferences.message_timings() == BEFORE
    assert controller.manager.protocol_metadata == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP
    }


def test_a_run_started_under_the_dialog_changes_nothing(controller, answer):
    answer(AFTER, while_open=lambda: controller.trait_set(editable=False))
    controller.button.click()

    assert controller.preferences.message_timings() == BEFORE
    assert not controller.button.isEnabled()


def test_undo_restores_the_record_and_leaves_the_preference(controller, answer):
    history = ProtocolHistory(manager=controller.manager)

    answer(AFTER)
    controller.button.click()
    assert history.undo_name == "Edit Protocol Run Settings"

    history.undo()

    assert controller.manager.protocol_metadata == {
        STEP_MESSAGE_TIMING_KEY: MESSAGE_BEFORE_STEP
    }
    assert controller.preferences.message_timings() == AFTER


def test_the_tooltip_follows_the_preferences(controller):
    controller.preferences.step_message_timing = MESSAGE_AFTER_STEP

    assert "Step messages: after the step" in controller.button.toolTip()
    assert "Group messages: before the group" in controller.button.toolTip()


def test_only_a_joined_laptop_hides_the_gear(controller, monkeypatch):
    monkeypatch.setattr(
        protocol_run_settings_controller, "is_joined_remote", lambda: True
    )
    joined = ProtocolRunSettingsController(
        manager=controller.manager,
        preferences=controller.preferences,
        button=ProtocolRunSettingsButton(),
        pane=controller.pane,
    )
    row = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(row)
    layout.addWidget(controller.button)
    layout.addWidget(joined.button)
    QtWidgets.QApplication.processEvents()

    assert controller.button.isVisibleTo(row)
    assert not joined.button.isVisibleTo(row)
