# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The DropBot self-test window: its view fits its model, the pre-flight
rules, the run request, and the shorted channels."""

# Standard library imports.
from functools import reduce

# Third-party imports.
import pytest

# Enthought library imports.
from traitsui.api import Group

# Microdrop package imports.
from dropbot_controller.consts import (
    SELF_TEST_DISCONNECTED_ERROR,
    DropbotSelfTestPreflight,
    DropbotSelfTestRunRequest,
    self_test_run_publisher,
)
from dropbot_tools_menu.self_tests.controllers import self_tests_controller
from dropbot_tools_menu.self_tests.models.self_tests_model import (
    DropbotSelfTestHubModel,
)
from dropbot_tools_menu.self_tests.views.preflight_view import preflight_view
from dropbot_tools_menu.self_tests.views.self_tests_view import (
    build_dropbot_self_tests_view,
)
from self_test_hub.consts import BaseSelfTestFinished

# Local imports.
from .simulated_results import SHORTED_CHANNELS, result_message

BOARD_TEST = "test_channels"
SHORTS_TEST = "test_shorts"


@pytest.fixture
def model(tmp_path):
    model = DropbotSelfTestHubModel()
    model.history.root_override = tmp_path

    return model


@pytest.fixture
def controller(model):
    """The controller, held for the test: its observers die with it."""
    return self_tests_controller.DropbotSelfTestHubController(model=model)


def _item_names(group):
    """The trait names of a group's items, from the model down."""
    for child in group.content:
        if isinstance(child, Group):
            yield from _item_names(child)

        elif child.name:
            yield f"{child.object}.{child.name}".removeprefix("object.")


def _missing_names(view, model):
    """The names in ``view`` that are no trait of ``model``."""

    def has_trait(name):
        *owners, trait_name = name.split(".")

        return reduce(getattr, owners, model).trait(trait_name) is not None

    return [name for name in _item_names(view.content) if not has_trait(name)]


def _run(model, *tests):
    """Start a run of ``tests`` without its requests; return its run_id."""
    model.request_preflight(list(tests))

    return model.start_run()["run_id"]


def test_the_views_name_traits_of_the_models(model):
    view = build_dropbot_self_tests_view()

    assert "shorts_text" in list(_item_names(view.content))
    assert _missing_names(view, model) == []
    assert _missing_names(preflight_view, model.preflight) == []


def test_a_test_without_the_board_starts_at_once(model):
    model.request_preflight([SHORTS_TEST])

    assert not model.preflight.test_board_required
    assert model.preflight.can_start


def test_a_board_test_waits_for_the_operators_word(model):
    preflight = model.preflight
    model.request_preflight([SHORTS_TEST, BOARD_TEST])

    assert preflight.test_board_required and not preflight.can_start

    # A chip reading is no proof of the test board.
    model.apply_preflight(DropbotSelfTestPreflight(chip_inserted=True))
    assert not preflight.can_start

    preflight.test_board_acknowledged = True
    assert preflight.can_start


def test_realtime_mode_holds_the_start(model):
    model.request_preflight([SHORTS_TEST])

    model.apply_preflight(DropbotSelfTestPreflight(realtime_mode=True))
    assert not model.preflight.can_start
    assert model.preflight.start_hint == "Turn realtime mode off to start"

    model.apply_preflight(DropbotSelfTestPreflight(realtime_mode=False))
    assert model.preflight.can_start


def test_a_disconnected_dropbot_holds_the_start_until_the_next_check(model):
    model.request_preflight([SHORTS_TEST])
    model.apply_preflight(DropbotSelfTestPreflight(error=SELF_TEST_DISCONNECTED_ERROR))

    assert not model.preflight.can_start
    assert SELF_TEST_DISCONNECTED_ERROR in model.preflight.start_hint

    model.cancel_preflight()
    model.request_preflight([SHORTS_TEST])

    assert model.preflight.board_connected


def test_the_request_carries_the_acknowledgement_of_its_own_run(
    controller, model, monkeypatch
):
    published = []
    monkeypatch.setattr(self_test_run_publisher, "publish", published.append)

    model.run_all_button = True
    model.preflight.start_button = True
    assert published == []

    model.preflight.test_board_acknowledged = True
    model.preflight.start_button = True

    request = DropbotSelfTestRunRequest.model_validate(published[0])
    assert request.test_board_acknowledged and request.run_all
    assert request.test_kwargs == {}

    model.apply_finished(BaseSelfTestFinished(run_id=request.run_id))
    model.run_all_button = True

    assert not model.preflight.test_board_acknowledged


def test_the_shorts_line_follows_the_last_result_that_lists_them(model):
    assert model.shorts_text == "Not tested yet"

    run_id = _run(model, SHORTS_TEST, BOARD_TEST)
    model.apply_result(result_message(run_id, SHORTS_TEST))
    shown = ", ".join(str(channel) for channel in SHORTED_CHANNELS)
    assert model.shorts_text == shown

    model.apply_result(result_message(run_id, BOARD_TEST, error="Timeout"))
    model.apply_result(result_message("another run", BOARD_TEST))
    assert model.shorts_text == shown

    clear = result_message(run_id, BOARD_TEST)
    clear.result["shorts"] = []
    model.apply_result(clear)
    assert model.shorts_text == "None found"


def test_shorts_are_disabled_between_runs_only(controller, model, monkeypatch):
    published = []
    monkeypatch.setattr(
        self_tests_controller.electrode_disable_request_publisher,
        "publish",
        lambda disabled_channels: published.append(disabled_channels),
    )
    assert not model.can_disable_shorts

    run_id = _run(model, SHORTS_TEST)
    model.apply_result(result_message(run_id, SHORTS_TEST))
    assert not model.can_disable_shorts

    model.apply_finished(BaseSelfTestFinished(run_id=run_id))
    assert model.can_disable_shorts

    model.disable_shorts_button = True
    assert published == [set(SHORTED_CHANNELS)]

    model.forget_shorts()
    assert not model.can_disable_shorts and model.shorts_text == "Not tested yet"


def test_viewing_an_old_run_leaves_shorts_and_test_rows_live(model):
    run_id = _run(model, SHORTS_TEST)
    model.apply_result(result_message(run_id, SHORTS_TEST))
    model.apply_finished(BaseSelfTestFinished(run_id=run_id))
    old = model.history.selected[0]

    run_id = _run(model, SHORTS_TEST)
    clear = result_message(run_id, SHORTS_TEST)
    clear.result["shorts"] = []
    clear.verdict = True
    model.apply_result(clear)
    model.apply_finished(BaseSelfTestFinished(run_id=run_id))
    row = next(row for row in model.rows if row.name == SHORTS_TEST)
    live_outcome = row.outcome
    model.history.selected = [old]

    assert model.shown_outputs.results[SHORTS_TEST]["shorts"] == SHORTED_CHANNELS
    assert model.outputs.results[SHORTS_TEST]["shorts"] == []
    assert not model.shorted_channels and not model.can_disable_shorts
    assert row.outcome == live_outcome
