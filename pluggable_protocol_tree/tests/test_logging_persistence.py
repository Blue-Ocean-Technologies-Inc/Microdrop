# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import json
from pathlib import Path

# Microdrop package imports.
from pluggable_protocol_tree.services.logging.persistence import LoggingPersistence
from pluggable_protocol_tree.services.logging.reporting import LoggingReport


def test_to_columnar_orders_and_fills():
    entries = [{"a": 1, "b": 2}, {"a": 3}]
    out = LoggingPersistence.to_columnar(entries, ["a", "b"])
    assert out == {"columns": ["a", "b"], "data": [[1, 3], [2, None]]}


def test_correct_rollover_adds_2_32_on_decrease():
    # uint32 wraps at 2**32; a decreasing instrument_time means a wrap.
    vals = [10, 20, 5, 15]  # wrap between index 1 and 2
    out = LoggingPersistence._correct_rollover(vals)
    assert out == [10, 20, 5 + 2**32, 15 + 2**32]


def test_correct_rollover_handles_none():
    assert LoggingPersistence._correct_rollover([10, None, 20]) == [10, None, 20]


def test_write_data_files_writes_json_and_csv(tmp_path):
    entries = [
        {"step_idx": 0, "instrument_time_us": 100, "Capacitance (pF)": 1.0},
        {"step_idx": 0, "instrument_time_us": 200, "Capacitance (pF)": 2.0},
    ]
    cols = ["step_idx", "instrument_time_us", "Capacitance (pF)"]
    json_path, csv_path = LoggingPersistence.write_data_files(
        tmp_path, "20260525_120000", entries, cols
    )
    assert json_path.exists() and json_path.suffix == ".json"
    assert csv_path.exists() and csv_path.suffix == ".csv"
    payload = json.loads(json_path.read_text())
    assert payload["columns"] == cols
    assert json_path.parent.name == "data"
    import pandas as pd

    df = pd.read_csv(csv_path)
    assert df.columns.tolist() == cols
    assert len(df) == 2


def test_correct_rollover_multiple_consecutive_wraps():
    vals = [4294967290, 5, 4294967200, 1]  # wraps at idx 1 and idx 3
    out = LoggingPersistence._correct_rollover(vals)
    assert out == [4294967290, 5 + 2**32, 4294967200 + 2**32, 1 + 2 * 2**32]


def test_write_data_files_rollover_corrects_instrument_time(tmp_path):
    entries = [
        {"instrument_time_us": 4000000000},
        {"instrument_time_us": 10},  # wrapped
    ]
    cols = ["instrument_time_us"]
    json_path, _ = LoggingPersistence.write_data_files(tmp_path, "t", entries, cols)
    payload = json.loads(json_path.read_text())
    col = payload["data"][0]
    assert col == [4000000000, 10 + 2**32]


def test_write_data_files_never_overwrites_another_run(tmp_path):
    cols = ["step_idx"]
    first, _ = LoggingPersistence.write_data_files(
        tmp_path, "20260525_120000", [{"step_idx": 1}], cols
    )
    second, second_csv = LoggingPersistence.write_data_files(
        tmp_path, "20260525_120000", [{"step_idx": 2}], cols
    )

    assert first != second and second.stem == second_csv.stem
    assert json.loads(first.read_text())["data"] == [[1]]
    assert json.loads(second.read_text())["data"] == [[2]]


def _write_another_run_meanwhile(monkeypatch, write_other):
    """Run ``write_other`` between the next file's naming and its writing."""
    write_text = Path.write_text

    def _interrupted(path, *args, **kwargs):
        monkeypatch.setattr(Path, "write_text", write_text)
        write_other()

        return write_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", _interrupted)


def test_data_files_written_at_once_get_their_own_names(tmp_path, monkeypatch):
    def _write(step_idx):
        LoggingPersistence.write_data_files(
            tmp_path, "20260525_120000", [{"step_idx": step_idx}], ["step_idx"]
        )

    _write_another_run_meanwhile(monkeypatch, lambda: _write(2))
    _write(1)

    written = {
        path.name: json.loads(path.read_text())["data"]
        for path in (tmp_path / "data").glob("*.json")
    }
    assert written == {
        "data_20260525_120000.json": [[1]],
        "data_20260525_120000_2.json": [[2]],
    }
    assert len(list((tmp_path / "data").glob("*.csv"))) == 2


def test_reports_written_at_once_get_their_own_names(tmp_path, monkeypatch):
    # A stamp without a time part: the same however long the test takes.
    monkeypatch.setattr(
        "pluggable_protocol_tree.services.logging.reporting.RUN_TIMESTAMP_FMT", "now"
    )
    _write_another_run_meanwhile(
        monkeypatch, lambda: LoggingReport.write_report(tmp_path, "second")
    )
    LoggingReport.write_report(tmp_path, "first")

    reports = {p.name: p.read_text() for p in (tmp_path / "reports").iterdir()}
    assert reports == {"report_now.html": "first", "report_now_2.html": "second"}
