# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The shared hub model and run outputs on their own base classes, with a
fake provider: a run from Start to its finished message, and the abort."""

# Third-party imports.
import pytest

# Local imports.
from ..consts import (
    OUTCOME_FAIL,
    OUTCOME_NOT_RUN,
    OUTCOME_PASS,
    OUTCOME_QUEUED,
    OUTCOME_RUNNING,
    OUTPUT_VIEW_BOTH,
    OUTPUT_VIEW_PLOTS,
    OUTPUT_VIEW_REPORT,
    BaseSelfTestFinished,
    BaseSelfTestPreflight,
    BaseSelfTestRunRequest,
    SelfTestProgress,
    SelfTestResult,
)
from ..models.hub_model import BaseSelfTestHubModel
from ..models.run_outputs import BaseSelfTestRunOutputs
from .fake_provider import PLAIN_TEST, PLOTTED_TEST, TITLES, FakeSelfTestProvider


@pytest.fixture
def model(tmp_path):
    model = BaseSelfTestHubModel(provider=FakeSelfTestProvider())
    model.history.root_override = tmp_path

    return model


def test_a_missing_provider_is_refused_at_construction():
    with pytest.raises(ValueError, match="provider"):
        BaseSelfTestHubModel()


def _start(model, tests):
    model.request_preflight(tests)
    model.apply_preflight(BaseSelfTestPreflight())

    return model.start_run()


def _result(name, run_id="run", verdict=True):
    return SelfTestResult(
        run_id=run_id,
        name=name,
        title=TITLES[name],
        verdict=verdict,
        result={"value": 1},
    )


def _outcomes(model):
    return {row.name: row.outcome for row in model.rows}


def test_a_run_goes_from_start_to_finished(model):
    tests = [PLOTTED_TEST, PLAIN_TEST]

    request = BaseSelfTestRunRequest(**_start(model, tests))
    run_id = request.run_id

    assert request.tests == tests
    assert model.running and model.run_id == run_id
    assert _outcomes(model) == dict.fromkeys(tests, OUTCOME_QUEUED)

    model.apply_progress(
        SelfTestProgress(run_id=run_id, phase="start", name=PLOTTED_TEST, total=2)
    )

    assert model.run_acknowledged
    assert _outcomes(model)[PLOTTED_TEST] == OUTCOME_RUNNING

    for name in tests:
        model.apply_result(_result(name, run_id))

    assert _outcomes(model) == dict.fromkeys(tests, OUTCOME_PASS)
    assert list(model.outputs.results) == tests

    model.apply_finished(BaseSelfTestFinished(run_id=run_id))

    assert model.idle and model.outputs.report_markdown
    assert model.progress == 100
    assert model.summary.startswith("Self-test done")
    assert model.default_restore_note in model.summary


@pytest.mark.parametrize(
    ("chosen", "shown"),
    [
        (OUTPUT_VIEW_PLOTS, OUTPUT_VIEW_REPORT),
        (OUTPUT_VIEW_BOTH, OUTPUT_VIEW_BOTH),
    ],
)
def test_a_run_brings_the_report_and_abort_into_view(model, chosen, shown):
    model.output_view = chosen
    model.show_run_controls = False

    _start(model, [PLAIN_TEST])

    assert model.output_view == shown
    assert model.show_run_controls


def test_all_tests_are_selected_or_deselected_at_once(model):
    model.rows[0].selected = False

    model.select_all_button = True
    assert model.selected_test_names() == model.all_test_names()

    model.deselect_all_button = True
    assert model.selected_test_names() == []


def test_a_failed_test_fails_the_run(model):
    run_id = _start(model, [PLAIN_TEST])["run_id"]

    model.apply_result(_result(PLAIN_TEST, run_id, verdict=False))
    model.apply_finished(BaseSelfTestFinished(run_id=run_id))

    assert _outcomes(model)[PLAIN_TEST] == OUTCOME_FAIL
    assert model.summary.startswith("Self-test FAILED")


def test_an_acknowledged_abort_waits_for_the_finished_message(model):
    run_id = _start(model, [PLAIN_TEST])["run_id"]
    model.apply_progress(SelfTestProgress(run_id=run_id, phase="start", total=1))

    assert model.mark_aborting() is False
    assert model.running and model.aborting
    assert model.summary == model.stopping_text

    model.apply_finished(BaseSelfTestFinished(run_id=run_id, cancelled=True))

    assert model.idle and not model.aborting
    assert model.summary == "Self-test STOPPED"
    assert _outcomes(model)[PLAIN_TEST] == OUTCOME_NOT_RUN


def test_an_unacknowledged_abort_drops_the_run(model):
    _start(model, [PLAIN_TEST])

    assert model.mark_aborting() is True
    assert model.idle
    assert _outcomes(model)[PLAIN_TEST] == OUTCOME_NOT_RUN


@pytest.fixture
def outputs():
    return BaseSelfTestRunOutputs(provider=FakeSelfTestProvider())


def test_outputs_keep_what_the_provider_makes_of_a_result(outputs):
    outputs.add_result(_result(PLAIN_TEST))

    assert outputs.results == {PLAIN_TEST: {"value": 1, "title": "Plain"}}
    assert outputs.display_markdown == "# Plain"


def test_only_a_plottable_test_gets_a_figure(outputs):
    outputs.add_result(_result(PLAIN_TEST))
    outputs.add_result(_result(PLOTTED_TEST))

    assert [plot.name for plot in outputs.plots] == [PLOTTED_TEST]
    assert outputs.selected_plot.figure is not None


def test_the_report_is_saved_by_the_provider(outputs, tmp_path):
    path = tmp_path / "report.md"
    outputs.add_result(_result(PLAIN_TEST))

    outputs.save_report(path)

    assert outputs.report_status == f"Saved to {path}"
    assert path.read_text(encoding="utf-8") == "# Plain"


def test_a_report_that_fails_to_format_keeps_the_results():
    class BrokenReportProvider(FakeSelfTestProvider):
        def format_report(self, results):
            raise ValueError("broken")

    outputs = BaseSelfTestRunOutputs(provider=BrokenReportProvider())

    outputs.add_result(_result(PLAIN_TEST))

    assert PLAIN_TEST in outputs.results
    assert outputs.report_markdown.startswith("Report formatting failed")
