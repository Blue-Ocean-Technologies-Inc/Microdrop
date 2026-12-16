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
publishers."""

# Third-party imports.
import pytest

# Local imports.
from ..consts import SelfTestProgress
from ..controllers.hub_controller import BaseSelfTestHubController
from ..models.hub_model import BaseSelfTestHubModel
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
