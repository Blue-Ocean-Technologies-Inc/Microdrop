# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Exercise archived runs without writing to the user data directory."""

# Standard library imports.
import json
import logging
from datetime import timedelta
from math import isnan

# Third-party imports.
import pytest

# Local imports.
from ..consts import (
    HISTORY_FILENAME,
    BaseSelfTestFinished,
    BaseSelfTestPreflight,
    SelfTestResult,
)
from ..controllers import hub_controller
from ..controllers.hub_controller import BaseSelfTestHubController
from ..models.hub_model import BaseSelfTestHubModel
from ..models.run_history import comparison_markdown, load_run, save_run, trash_run
from .fake_provider import PLAIN_TEST, PLOTTED_TEST, FakeSelfTestProvider


@pytest.fixture
def model(tmp_path):
    provider = FakeSelfTestProvider(report_formats=[("HTML", "*.html")])
    model = BaseSelfTestHubModel(provider=provider)
    model.history.root_override = tmp_path / "history"

    return model


def _receive(model, name=PLAIN_TEST, **fields):
    model.apply_result(
        SelfTestResult(
            run_id=model.run_id,
            name=name,
            **{"title": "Plain", "verdict": True, **fields},
        )
    )


def _finish(model, **fields):
    model.apply_finished(BaseSelfTestFinished(run_id=model.run_id, **fields))


def _start(model):
    model.request_preflight([PLAIN_TEST, PLOTTED_TEST], run_all=True)
    model.start_run()


def test_round_trip_including_nan_and_timestamp_collision(model):
    _start(model)
    _receive(model, result={"samples": [2.0, float("nan")]})
    _receive(model, PLOTTED_TEST, title="Plotted", verdict=None, duration=2.0)
    _finish(model)
    (row,) = model.history.selected
    run = load_run(row.folder)
    duplicate = save_run(model.history.root(), run)

    assert duplicate != row.folder
    assert run.requested_tests == [PLAIN_TEST, PLOTTED_TEST] and run.run_all
    assert [message.name for message in run.results] == [PLAIN_TEST, PLOTTED_TEST]
    assert isnan(run.results[0].result["samples"][1])
    assert row.tests == "1 of 1 passed"
    assert model.shown_outputs is model.outputs

    model.history.refresh()

    assert len(model.history.rows) == 2
    assert model.history.selected == [row]


def test_an_older_run_opens_apart_from_the_live_outputs(model):
    _start(model)
    _receive(model, verdict=False)
    _finish(model)
    _start(model)
    _receive(model)
    _finish(model)

    newest, oldest = model.history.rows
    live_results = dict(model.outputs.results)
    model.history.selected = [oldest]

    assert model.shown_outputs is not model.outputs
    assert model.outputs.results == live_results
    assert model.rows[0].outcome_is_bad is False

    model.history.selected = []
    assert model.shown_outputs is model.outputs


def test_a_run_without_its_final_message_is_saved(model):
    _start(model)
    _receive(model)
    model.apply_preflight(BaseSelfTestPreflight(running=False))
    (row,) = model.history.rows

    assert model.idle and row.outcome == "Error"


def test_a_run_declared_lost_is_corrected_in_place(model):
    _start(model)
    _receive(model)
    model.apply_preflight(BaseSelfTestPreflight(running=False))
    (lost,) = model.history.rows

    # The run goes on after all: a reply had overtaken its messages.
    model.apply_preflight(BaseSelfTestPreflight(running=True, run_id=model.run_id))
    _receive(model, PLOTTED_TEST, title="Plotted")
    _finish(model)
    (row,) = model.history.rows
    run = load_run(row.folder)

    assert row.folder == lost.folder and row.outcome == "Passed"
    assert [message.name for message in run.results] == [PLAIN_TEST, PLOTTED_TEST]


def test_corrupt_foreign_and_newer_folders_are_skipped(model, caplog):
    _start(model)
    _receive(model)
    _finish(model)
    (row,) = model.history.rows
    root = row.folder.parent
    corrupt = root / "corrupt"
    foreign = root / "foreign"
    newer = root / "newer"

    for folder in (corrupt, foreign, newer):
        folder.mkdir()

    (corrupt / HISTORY_FILENAME).write_text("{", encoding="utf-8")
    new_json = load_run(row.folder).model_copy(update={"schema_version": 999})
    (newer / HISTORY_FILENAME).write_text(new_json.model_dump_json(), encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        model.history.refresh()
        model.history.refresh()

    assert model.history.rows == [row]
    assert (
        sum("Skipping self-test folder" in record.message for record in caplog.records)
        == 3
    )


def test_storage_failure_leaves_the_model_idle(model):
    root = model.history.root()
    root.touch()
    _start(model)
    _receive(model)
    _finish(model)

    assert model.idle
    assert model.outputs.report_status.startswith("History save FAILED")


def test_refused_run_is_not_saved(model):
    _start(model)
    _receive(model)
    _finish(model, refused_reason="board busy")

    assert model.idle
    assert not model.history.root().exists()


def test_adopted_and_stopped_run_is_saved_as_partial(model):
    model.apply_preflight(BaseSelfTestPreflight(run_id="adopted", running=True))
    _receive(model)
    _finish(model, cancelled=True)
    (row,) = model.history.rows
    run = load_run(row.folder)

    assert run.partial and run.cancelled
    assert row.outcome == "Stopped"
    assert "partial" in model.showing_run


def test_adopted_run_includes_a_failure_from_before_capture(model):
    model.apply_preflight(BaseSelfTestPreflight(run_id="adopted", running=True))
    _receive(model, PLOTTED_TEST, title="Plotted")
    _finish(model, verdicts={PLAIN_TEST: False, PLOTTED_TEST: False, "unknown": None})
    (row,) = model.history.rows
    run = load_run(row.folder)

    assert row.outcome == "Failed"
    assert row.tests == "1 of 2 passed, 1 no data"
    assert f"{PLAIN_TEST}: Failed" in row.tooltip
    assert "Plotted: Passed" in row.tooltip
    assert f"| {PLAIN_TEST} | Failed |" in comparison_markdown([run])
    assert "| unknown | No data |" in comparison_markdown([run])


def test_finished_error_list_fills_in_a_missing_result(model):
    class FinishedWithErrors(BaseSelfTestFinished):
        errored: list[str]

    model.apply_preflight(BaseSelfTestPreflight(run_id="adopted", running=True))
    _receive(model, PLOTTED_TEST, title="Plotted")
    model.apply_finished(
        FinishedWithErrors(
            run_id=model.run_id, verdicts={PLAIN_TEST: None}, errored=[PLAIN_TEST]
        )
    )
    (row,) = model.history.rows
    run = load_run(row.folder)

    assert run.errored == [PLAIN_TEST]
    assert row.outcome == "Error"
    assert row.tests == "1 of 1 passed, 1 error"
    assert f"{PLAIN_TEST}: Error" in row.tooltip
    assert f"| {PLAIN_TEST} | Error |" in comparison_markdown([run])


def test_verdicts_alone_do_not_create_a_history_run(model):
    model.apply_preflight(BaseSelfTestPreflight(run_id="adopted", running=True))
    _finish(model, verdicts={PLAIN_TEST: False})

    assert not model.history.root().exists()


def test_cancelled_result_takes_precedence_over_its_error(model):
    _start(model)
    _receive(model, cancelled=True, error="Interrupted")
    _finish(model, cancelled=True)
    (row,) = model.history.rows
    run = load_run(row.folder)

    assert row.outcome == "Stopped"
    assert row.tests == "1 stopped"
    assert "Plain: Stopped" in row.tooltip
    assert "| Plain | Stopped |" in comparison_markdown([run])


def test_version_one_run_loads_without_the_new_fields(model):
    _start(model)
    _receive(model)
    _finish(model)
    (row,) = model.history.rows
    path = row.folder / HISTORY_FILENAME
    run = load_run(row.folder)
    path.write_text(
        run.model_dump_json(exclude={"verdicts", "errored", "device_state"}),
        encoding="utf-8",
    )

    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1
    assert load_run(row.folder) == run


def test_compare_orders_runs_and_escapes_cells(model):
    _start(model)
    _receive(model, title="Voltage | sweep\nV", verdict=False, duration=1.2)
    _finish(model)
    old = load_run(model.history.rows[0].folder)
    new = old.model_copy(
        update={
            "started": old.started + timedelta(minutes=1),
            "device": "bd | A",
            "results": [
                SelfTestResult(
                    run_id="new",
                    name=PLOTTED_TEST,
                    title="Plotted",
                    error="Timed out",
                )
            ],
        }
    )

    markdown = comparison_markdown([new, old])

    assert "Failed |" in markdown.splitlines()[0]
    assert "bd &#124; A" in markdown
    assert "| Voltage &#124; sweep V | Failed (1.2\u00a0s) | Not run |" in markdown
    assert "| Plotted | Not run | Error |" in markdown


def test_trash_only_accepts_direct_run_folders(model, tmp_path):
    _start(model)
    _receive(model)
    _finish(model)
    root = model.history.root()
    valid = model.history.rows[0].folder
    foreign = root / "foreign"
    foreign.mkdir()
    nested = foreign / "nested"
    outside = tmp_path / "outside"

    for folder in (nested, outside):
        folder.mkdir()
        (folder / HISTORY_FILENAME).touch()

    trashed = []

    for folder in (foreign, nested, outside):
        with pytest.raises(ValueError):
            trash_run(root, folder, trashed.append)

    trash_run(root, valid, trashed.append)
    assert trashed == [str(valid)]


def test_finished_run_only_writes_json(model, monkeypatch):
    def fail(*args):
        pytest.fail("A run wrote a report automatically")

    monkeypatch.setattr(FakeSelfTestProvider, "save_report", fail)
    controller = BaseSelfTestHubController(model=model)
    _start(model)
    _receive(model)
    _finish(model)
    (row,) = model.history.rows

    assert not controller.is_panel_open()
    assert model.idle and model.history.selected == [row]
    assert list(row.folder.iterdir()) == [row.folder / HISTORY_FILENAME]
    assert model.outputs.report_status == ""


def test_history_report_opens_html_from_an_older_run(model, monkeypatch):
    opened = []

    def open_url(url):
        opened.append(url.toLocalFile())

        return True

    def save_html(self, results, path):
        cursor = hub_controller.QtWidgets.QApplication.overrideCursor()
        assert cursor.shape() == hub_controller.QtCore.Qt.CursorShape.WaitCursor
        path.write_text(f"<h1>{results[PLAIN_TEST]['title']}</h1>", encoding="utf-8")

        return path, str(path)

    monkeypatch.setattr(FakeSelfTestProvider, "save_report", save_html)
    monkeypatch.setattr(hub_controller.QtGui.QDesktopServices, "openUrl", open_url)
    controller = BaseSelfTestHubController(model=model)
    _start(model)
    _receive(model, title="Older result")
    _finish(model)
    _start(model)
    _receive(model, title="Live result")
    _finish(model)
    newest, oldest = model.history.rows
    path = oldest.folder / "report.html"
    path.write_text("Previous report", encoding="utf-8")
    model.history.selected = [newest, oldest]
    model.history.report_button = True
    assert not opened

    model.history.selected = [oldest]
    model.history.report_button = True

    assert path.read_text(encoding="utf-8") == "<h1>Older result</h1>"
    assert newest.folder.joinpath("report.html").exists() is False
    assert opened == [path.as_posix()]
    assert hub_controller.QtWidgets.QApplication.overrideCursor() is None
    assert controller.model.history.selected == [oldest]


def test_report_failure_keeps_the_run(model, monkeypatch):
    def fail(self, results, path):
        raise OSError("disk full")

    def no_browser(url):
        pytest.fail("A failed export tried to open a browser")

    errors = []
    monkeypatch.setattr(FakeSelfTestProvider, "save_report", fail)
    monkeypatch.setattr(hub_controller.QtGui.QDesktopServices, "openUrl", no_browser)
    monkeypatch.setattr(
        hub_controller, "error", lambda parent, message, **kw: errors.append(message)
    )
    controller = BaseSelfTestHubController(model=model)
    _start(model)
    _receive(model)
    _finish(model)
    model.history.report_button = True

    assert controller.model.idle
    assert load_run(model.history.rows[0].folder).run_id == model.run_id
    assert len(errors) == 1 and "disk full" in errors[0]
