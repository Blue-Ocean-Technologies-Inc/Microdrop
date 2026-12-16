# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The shared hub controller's requests, through a fake provider's recording
publishers, and what it does when a device leaves it unconfigured."""

# Standard library imports.
import logging
from unittest.mock import MagicMock

# Third-party imports.
import pytest

# Enthought library imports.
from traitsui.api import View
from traitsui.ui import UIInfo

# Local imports.
from ..consts import SelfTestProgress
from ..controllers import hub_controller
from ..controllers.hub_controller import BaseSelfTestHubController
from ..models.hub_model import BaseSelfTestHubModel
from ..views import hub_view
from .fake_provider import PLAIN_TEST, PLOTTED_TEST, FakeSelfTestProvider


@pytest.fixture
def controller():
    """The controller, held for the test: its observers die with it."""
    model = BaseSelfTestHubModel(provider=FakeSelfTestProvider())

    return BaseSelfTestHubController(model=model)


def _published_runs(controller):
    return [run.run_id for run in controller.model.provider.run_publisher.published]


def test_start_publishes_the_run_the_model_tracks(controller):
    model = controller.model

    controller.request_run([PLAIN_TEST])
    model.preflight.start_button = True

    assert model.running
    assert _published_runs(controller) == [model.run_id]


def test_a_request_during_the_pre_flight_is_refused(controller):
    controller.request_run([PLAIN_TEST])

    controller.request_run([PLOTTED_TEST])

    assert controller.model.pending_tests == [PLAIN_TEST]
    assert _published_runs(controller) == []


def test_a_request_during_a_run_is_refused(controller):
    model = controller.model
    controller.request_run([PLAIN_TEST])
    model.preflight.start_button = True
    run_id = model.run_id

    controller.request_run([PLOTTED_TEST])

    assert not model.preflight_pending
    assert model.running and _published_runs(controller) == [run_id]


def test_abort_stops_whatever_runs(controller):
    model = controller.model
    controller.request_run([PLAIN_TEST])
    model.preflight.start_button = True
    model.apply_progress(SelfTestProgress(run_id=model.run_id, phase="start", total=1))

    model.abort_button = True

    aborts = model.provider.abort_publisher.published
    assert [abort.run_id for abort in aborts] == [""]
    assert model.aborting


def test_a_report_without_formats_is_not_saved(controller, monkeypatch, caplog):
    dialogs = []
    monkeypatch.setattr(
        hub_controller, "file_dialog", lambda **options: dialogs.append(options)
    )
    controller.model.provider.report_formats = []

    with caplog.at_level(logging.ERROR, logger=hub_controller.__name__):
        # Called directly: Traits would swallow an observer's exception.
        controller._save_report(None)

    assert dialogs == []
    assert "report_formats" in caplog.text
    assert controller.model.outputs.report_status.startswith("Not saved")


def test_a_missing_panel_view_opens_the_shared_one(controller, monkeypatch, caplog):
    shared_view = View()
    opened = []
    fitted = []
    window = object()

    def edit_traits(self, view, parent):
        opened.append(view)
        self.info = MagicMock(spec=UIInfo)
        self.info.ui = MagicMock(control=window)

    monkeypatch.setattr(hub_view, "build_self_tests_view", lambda: shared_view)
    monkeypatch.setattr(BaseSelfTestHubController, "edit_traits", edit_traits)
    monkeypatch.setattr(hub_controller, "fit_window_on_screen", fitted.append)

    with caplog.at_level(logging.WARNING, logger=hub_controller.__name__):
        controller.open_panel()

    assert len(opened) == 1 and opened[0] is shared_view
    assert "panel_view" in caplog.text
    assert fitted == [window]

    # Raising the open panel does not fit it again.
    controller.info.ui.control = MagicMock()
    controller.open_panel()

    assert len(opened) == 1 and fitted == [window]
