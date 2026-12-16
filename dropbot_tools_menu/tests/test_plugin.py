# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The plugin owns one self-test window for the session, and tells the
reminder of each finished run."""

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.qt import QtWidgets

# Microdrop package imports.
from dropbot_controller.consts import (
    DROPBOT_DISCONNECTED,
    SELF_TEST_TITLES,
    DropbotSelfTestFinished,
)
from dropbot_tools_menu import plugin as plugin_module
from dropbot_tools_menu import self_test_reminder_controller
from dropbot_tools_menu.consts import TEST_BOARD_DOCS_URL
from dropbot_tools_menu.menus import SelfTestsAction, dropbot_tools_menu_factory
from dropbot_tools_menu.self_tests.views.test_board_view import (
    TEST_BOARD_THUMBNAIL_PX,
)
from self_test_hub.controllers import hub_controller
from template_status_and_controls import base_message_handler

# Local imports.
from .simulated_results import result_message


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    """A started plugin without a broker, an application or saved window
    places."""
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    for module in (plugin_module, base_message_handler):
        monkeypatch.setattr(
            module,
            "generate_class_method_dramatiq_listener_actor",
            lambda **options: None,
        )

    monkeypatch.setattr(
        base_message_handler, "unregister_dramatiq_listener_actor", lambda name: None
    )
    monkeypatch.setattr(hub_controller, "publish_message", lambda **message: None)
    monkeypatch.setattr("traitsui.ui.traits_home", lambda: str(tmp_path))

    plugin = plugin_module.DropbotToolsMenuPlugin()
    plugin.start()
    plugin.self_tests_model.history.root_override = tmp_path / "history"

    yield plugin

    plugin.stop()


def test_the_menu_has_one_self_test_entry(plugin):
    names = [item.name for item in dropbot_tools_menu_factory(plugin).items]

    assert names == [
        "Self &Tests...",
        "&Search for DropBot Connection",
        "&Reboot Dropbot",
    ]


def test_a_second_click_keeps_the_open_window(plugin):
    action = SelfTestsAction(plugin=plugin)
    controller = plugin.self_tests_controller

    action.perform(None)
    window = controller.info.ui.control
    action.perform(None)

    assert controller.info.ui.control is window
    assert window.isVisible() and not window.isModal()


def test_the_test_board_pictures_are_always_shown(plugin):
    plugin.open_self_tests()
    window = plugin.self_tests_controller.info.ui.control
    QtWidgets.QApplication.processEvents()

    pictures = [
        widget
        for widget in window.findChildren(QtWidgets.QFrame)
        if type(widget).__name__ == "QImageView"
    ]

    assert len(pictures) == 5

    for picture in pictures:
        assert picture.isVisible()
        # An image pyface cannot find is a small "?", not a null pixmap.
        assert picture.pixmap().width() > TEST_BOARD_THUMBNAIL_PX
        assert picture.height() == TEST_BOARD_THUMBNAIL_PX


def test_the_test_board_documentation_link_opens(plugin):
    plugin.open_self_tests()
    window = plugin.self_tests_controller.info.ui.control

    (link,) = [
        label
        for label in window.findChildren(QtWidgets.QLabel)
        if TEST_BOARD_DOCS_URL in label.text()
    ]

    assert link.openExternalLinks()


def test_the_test_board_steps_open_once_beside_the_window(plugin):
    plugin.open_self_tests()
    model, controller = plugin.self_tests_model, plugin.self_tests_controller

    model.test_board_steps_button = True
    dialog = controller._test_board_dialog
    model.test_board_steps_button = True

    assert controller._test_board_dialog is dialog
    assert dialog.isVisible() and not dialog.isModal()
    assert len(dialog.images) == 5

    dialog.close()
    assert controller._test_board_dialog is None

    model.test_board_steps_button = True
    controller.close_panel()
    assert controller._test_board_dialog is None


def test_a_finished_full_run_resolves_the_reminder(plugin, monkeypatch, tmp_path):
    resolved = []
    monkeypatch.setattr(
        self_test_reminder_controller, "notifications_data_dir", lambda: tmp_path
    )
    monkeypatch.setattr(
        self_test_reminder_controller.notification_resolve_publisher,
        "publish",
        resolved.append,
    )
    handler = plugin.self_tests_message_handler
    verdicts = {**dict.fromkeys(SELF_TEST_TITLES), "test_shorts": False}

    handler._finish_run(DropbotSelfTestFinished(run_id="one", cancelled=True))
    assert resolved == [] and not plugin.self_test_reminder.last_run

    handler._finish_run(DropbotSelfTestFinished(run_id="two", verdicts=verdicts))
    assert [message["resolution"] for message in resolved] == [
        "Self test finished · 1 failed"
    ]
    assert plugin.self_test_reminder.last_run


def test_a_disconnect_forgets_the_shorts_found(plugin):
    plugin.self_tests_model.trait_set(shorted_channels=[18], shorts_tested=True)

    plugin._listener_actor_routine("", DROPBOT_DISCONNECTED)

    # GUI.invoke_later takes two passes: its post, then its timer.
    for _ in range(2):
        QtWidgets.QApplication.processEvents()

    assert plugin.self_tests_model.shorted_channels == []
    assert not plugin.self_tests_model.shorts_tested


def test_a_stopped_plugin_ignores_a_late_request(plugin):
    plugin.open_self_tests()
    plugin.stop()

    plugin.open_self_tests()

    assert plugin.self_tests_controller is None


def test_closing_the_window_mid_run_keeps_the_listener_and_history(plugin, monkeypatch):
    callbacks = []
    monkeypatch.setattr(
        hub_controller.CallbackTimer,
        "single_shot",
        lambda **kw: callbacks.append(kw["callback"]),
    )
    plugin.open_self_tests()
    controller = plugin.self_tests_controller
    model = plugin.self_tests_model
    handler = plugin.self_tests_message_handler
    model.request_preflight(["test_shorts"])
    run_id = model.start_run()["run_id"]
    controller.close_panel()

    handler._on_self_test_result_triggered(
        result_message(run_id, "test_shorts").model_dump_json()
    )
    handler._on_self_test_finished_triggered(
        DropbotSelfTestFinished(run_id=run_id).model_dump_json()
    )

    QtWidgets.QApplication.processEvents()
    QtWidgets.QApplication.processEvents()

    assert not controller.is_panel_open()
    assert model.idle and len(model.history.rows) == 1
    assert len(callbacks) == 1
