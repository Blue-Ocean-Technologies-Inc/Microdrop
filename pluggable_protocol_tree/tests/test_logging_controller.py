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
import threading
from types import SimpleNamespace

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import Event, HasTraits

# Microdrop package imports.
import pluggable_protocol_tree.services.logging.listener as L
import pluggable_protocol_tree.services.logging.models as logging_models
from device_viewer.consts import CHANNEL_AREAS_KEY
from pluggable_protocol_tree.services.logging.consts import FORCE_COLUMN
from pluggable_protocol_tree.services.logging.controller import (
    ProtocolLoggingController,
)
from pluggable_protocol_tree.services.logging.models import LoggingDeviceContext
from pluggable_protocol_tree.services.logging.persistence import LoggingPersistence
from pluggable_protocol_tree.services.logging.reporting import LoggingReport

# Microdrop utils imports.
from microdrop_utils.force_math_helpers import force_for_step


class _FakeRow:
    uuid = "row-uuid"
    name = "Step A"
    path = (0,)


def _step_started_event(row):
    """The traits change event ``_on_step_started`` observes: ``.new`` is
    the (row, step_index, step_total) tuple ``step_started`` fires with
    (#8503b7c7, Qt signals -> Traits events)."""
    return SimpleNamespace(new=(row, 0, 1))


def _ctx(tmp_path):
    return LoggingDeviceContext(
        experiment_directory=tmp_path,
        device_svg_path=None,
        channel_areas={5: 2.0, 6: 3.0},
        capacitance_per_unit_area=2.0,
    )


def _immediate(run):
    run.flush()


def test_start_logging_preview_is_noop(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=True)
    assert c._ingestion is None
    assert L.get_active_logger() is None


def test_actuation_area_summed_from_channel_areas(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5, 6]}))
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    e = c._ingestion.entries[-1]
    assert e["Actuated Area (mm^2)"] == 5.0  # 2.0 + 3.0
    assert e["actuated_channels"] == [5, 6]
    c.stop_logging()


def test_actuation_logged_when_an_electrode_has_no_channel(tmp_path, monkeypatch):
    # An electrode without a channel reached app_globals as the key "null".
    monkeypatch.setattr(
        logging_models, "app_globals", {CHANNEL_AREAS_KEY: {"null": 9.0, "5": 2.0}}
    )
    context = LoggingDeviceContext(
        experiment_directory=tmp_path,
        device_svg_path=None,
        capacitance_per_unit_area=2.0,
    )
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(context, n_steps=1, preview_mode=False)

    try:
        c._on_step_started(_step_started_event(_FakeRow()))
        c.on_actuation(json.dumps({"channels": [5]}))

        assert context.channel_areas == {5: 2.0}
        assert c._ingestion._actuated_channels == [5]
        assert c._ingestion._actuated_area == 2.0

    finally:
        c.stop_logging()


def test_flush_writes_artifacts_and_clears_sink(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    assert L.get_active_logger() is c
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5]}))
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    c.stop_logging()
    assert list((tmp_path / "data").glob("data_*.json"))
    assert list((tmp_path / "data").glob("data_*.csv"))
    assert list((tmp_path / "reports").glob("report_*.html"))
    assert L.get_active_logger() is None


def test_on_actuation_ignores_non_dict_json(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation("[1, 2, 3]")  # valid JSON, but a list -> must not raise
    c.on_actuation("not json")  # malformed -> must not raise
    # capacitance still logs with whatever actuation state exists (empty)
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    assert c._ingestion.entries[-1]["actuated_channels"] == []
    c.stop_logging()


def _ctx_no_cpa(tmp_path):
    return LoggingDeviceContext(
        experiment_directory=tmp_path,
        device_svg_path=None,
        channel_areas={5: 2.0},
        capacitance_per_unit_area=None,
    )


def test_on_calibration_populates_force(tmp_path):
    """CALIBRATION_DATA --> capacitance-per-unit-area = liquid - filler, so
    subsequent capacitance rows get a real force (legacy parity)."""
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx_no_cpa(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_calibration(
        json.dumps(
            {"liquid_capacitance_over_area": 5.0, "filler_capacitance_over_area": 3.0}
        )
    )
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    # cpa = 5 - 3 = 2.0
    assert c._ingestion.entries[-1][FORCE_COLUMN] == pytest.approx(
        force_for_step(100.0, 2.0)
    )
    c.stop_logging()


def test_on_calibration_ignores_invalid_liquid_le_filler(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx_no_cpa(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_calibration(
        json.dumps(
            {"liquid_capacitance_over_area": 2.0, "filler_capacitance_over_area": 5.0}
        )
    )
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    assert c._ingestion.entries[-1][FORCE_COLUMN] is None
    c.stop_logging()


def test_attach_only_wires_step_started():
    """attach must wire ONLY step_started — start/stop are pane-driven so a
    whole-protocol repeat run is one log, not stopped after rep 1. Executor
    signals are Traits events now, not Qt signals (#8503b7c7), so attach
    wires them via ``observe`` rather than ``connect``."""

    class _FakeSignals(HasTraits):
        step_started = Event()
        protocol_finished = Event()
        protocol_aborted = Event()
        protocol_error = Event()

        def __init__(self):
            super().__init__()
            self.observed_names = []

        def observe(self, handler, name, *args, **kwargs):
            self.observed_names.append(name)
            return super().observe(handler, name, *args, **kwargs)

    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=lambda ctrl: None
    )
    q = _FakeSignals()
    c.attach(q)

    assert q.observed_names == ["step_started"]


def test_logging_spans_multiple_reps_one_log(tmp_path):
    """One start_logging + many step_started (across simulated reps) + one
    stop_logging => a single artifact set with continuous step_idx."""
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=2, preview_mode=False)
    for _ in range(4):  # 2 steps x 2 reps
        c._on_step_started(_step_started_event(_FakeRow()))
        c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5]}))
        c.on_capacitance(
            json.dumps(
                {
                    "capacitance": "10pF",
                    "voltage": "100V",
                    "instrument_time_us": 1,
                    "reception_time": 2,
                }
            )
        )
    # not stopped between reps -> all four samples in one ingestion
    assert len(c._ingestion.entries) == 4
    step_idxs = [e["step_idx"] for e in c._ingestion.entries]
    assert step_idxs == [1, 2, 3, 4]  # continuous across reps
    c.stop_logging()
    assert list((tmp_path / "data").glob("data_*.json"))


def test_stop_logging_generate_report_false_writes_data_no_report(tmp_path):
    captured = []
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0,
        flush_scheduler=_immediate,
        completion_callback=captured.append,
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5]}))
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    c.stop_logging(generate_report=False)
    assert list((tmp_path / "data").glob("data_*.json"))
    assert not list((tmp_path / "reports").glob("report_*.html"))
    assert captured == [None]


def test_stop_logging_generate_report_true_invokes_callback_with_path(tmp_path):
    captured = []
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0,
        flush_scheduler=_immediate,
        completion_callback=captured.append,
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5]}))
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    c.stop_logging()  # generate_report defaults True
    assert len(captured) == 1 and captured[0] is not None
    assert captured[0].name.startswith("report_")


def test_stop_logging_overwrites_steps_metadata_with_actual_count(tmp_path):
    """The 'Steps' metadata row seeded as '0 / n' must be overwritten with
    the real completed-step count (self._step_idx) on stop, so the report's
    Metadata section doesn't show 0/n forever."""
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=3, preview_mode=False)
    assert c._ingestion.metadata["Steps"] == "0 / 3"
    c._on_step_started(_step_started_event(_FakeRow()))
    c._on_step_started(_step_started_event(_FakeRow()))  # 2 of 3 steps actually ran
    # Snapshot metadata BEFORE stop (which clears self._ingestion); the
    # report builder will read the same dict from ing.metadata at flush time.
    metadata = c._ingestion.metadata
    c.stop_logging()
    assert metadata["Steps"] == "2 / 3"
    assert "Completed Steps" not in metadata


def test_stop_logging_adds_start_stop_elapsed_time_metadata(tmp_path):
    """Legacy parity: the report metadata table includes Start Time, Stop
    Time, and Elapsed Time once a run stops."""
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    meta = c._ingestion.metadata
    c.stop_logging()
    for key in ("Start Time", "Stop Time", "Elapsed Time"):
        assert key in meta
    assert meta["Elapsed Time"].count(":") == 2  # "H:MM:SS"


def test_flush_drains_app_globals_media_captures_into_ingestion(tmp_path, monkeypatch):
    """Mirror legacy parity: the camera widget caches captures into
    app_globals["media_captures"] but doesn't publish the topic our
    listener subscribes to. The controller must drain the bucket at
    flush time so the report's Media Captures section sees them."""
    from pluggable_protocol_tree.services.logging import controller as ctrl_mod

    # In-memory stand-in for the Redis-backed app_globals dict.
    fake_globals = {}
    monkeypatch.setattr(ctrl_mod, "app_globals", fake_globals)

    img_path = tmp_path / "captures" / "img.png"
    vid_path = tmp_path / "captures" / "vid.mkv"
    img_path.parent.mkdir(parents=True)
    img_path.write_bytes(b"")
    vid_path.write_bytes(b"")
    # Each entry is a JSON-serialised MediaCaptureMessageModel — same shape
    # the camera widget's _cache_media_capture actor stores.
    seed = [
        '{"path":"' + str(img_path).replace("\\", "/") + '","type":"image"}',
        '{"path":"' + str(vid_path).replace("\\", "/") + '","type":"video"}',
    ]

    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    # start_logging cleared the bucket — seed it after start, the same way
    # captures land asynchronously during a real run.
    fake_globals["media_captures"] = list(seed)
    assert fake_globals["media_captures"] == seed
    # Snapshot the ingestion media dict before flush clears the ingestion.
    media = c._ingestion.media
    c._on_step_started(_step_started_event(_FakeRow()))
    c.stop_logging()
    assert str(img_path) in media["image"][0]
    assert str(vid_path) in media["video"][0]


def test_start_logging_resets_app_globals_media_bucket(tmp_path, monkeypatch):
    """Each run's report must only show that run's captures — start_logging
    clears the shared bucket before the run begins."""
    from pluggable_protocol_tree.services.logging import controller as ctrl_mod

    fake_globals = {"media_captures": ["leftover-from-previous-run"]}
    monkeypatch.setattr(ctrl_mod, "app_globals", fake_globals)

    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    assert fake_globals["media_captures"] == []


def test_log_metadata_forwards_to_ingestion_and_is_noop_without(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c.log_metadata({"Protocol Path": "<a>x</a>"})
    assert c._ingestion.metadata["Protocol Path"] == "<a>x</a>"
    c._ingestion = None
    c.log_metadata({"k": "v"})  # must not raise


# ---------------------------------------------------------------------------
# all_report_paths accumulator tests (legacy parity)
# ---------------------------------------------------------------------------


def test_all_report_paths_starts_empty():
    """Fresh controller has no report paths."""
    c = ProtocolLoggingController()
    assert c.all_report_paths == []


def test_all_report_paths_accumulates_across_runs(tmp_path):
    """Successful flushes append the report path; multiple runs on one
    controller instance accumulate. Matches legacy
    protocol_data_logger.all_report_paths semantics."""
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )

    # --- run 1 ---
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5]}))
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    c.stop_logging()
    assert len(c.all_report_paths) == 1

    # --- run 2 ---
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5]}))
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    c.stop_logging()
    assert len(c.all_report_paths) == 2

    # both paths exist on disk and end with .html
    for p in c.all_report_paths:
        assert p.exists()
        assert p.suffix == ".html"


def test_all_report_paths_does_not_grow_when_generate_report_is_false(tmp_path):
    """When the user declined report generation (generate_report=False),
    no path should land in the session list."""
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_actuation(json.dumps({"electrodes": ["a"], "channels": [5]}))
    c.on_capacitance(
        json.dumps(
            {
                "capacitance": "10pF",
                "voltage": "100V",
                "instrument_time_us": 1,
                "reception_time": 2,
            }
        )
    )
    c.stop_logging(generate_report=False)
    assert c.all_report_paths == []


# --- has_data() gates the run-report prompt -------------------------------


def test_has_data_false_before_start_and_in_preview(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    assert c.has_data() is False  # nothing started
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=True)
    assert c.has_data() is False  # preview -> no ingestion


def test_has_data_false_when_started_but_no_step_ran(tmp_path):
    """Stop on the loading screen: logging started, but no step_started — no
    meaningful data, so no report should be offered."""
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    assert c.has_data() is False
    c.stop_logging(generate_report=False)


def test_has_data_true_once_a_step_started(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    assert c.has_data() is True
    c.stop_logging(generate_report=False)


# --- report_failure_callback surfaces a requested-but-failed report --------


def test_report_failure_callback_fires_when_requested_report_fails(tmp_path):
    from unittest.mock import patch

    failures = []
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0,
        flush_scheduler=_immediate,
        report_failure_callback=lambda *failure: failures.append(failure),
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    with patch.object(
        LoggingReport, "build_html", side_effect=RuntimeError("render boom")
    ):
        c.stop_logging(generate_report=True)
    assert len(failures) == 1
    message, data_saved = failures[0]
    assert "render boom" in message
    assert data_saved is True


# --- externally contributed metadata / data rows (contribution topics) -----


def test_on_metadata_contribution_merges_into_report_metadata(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c.on_metadata_contribution(json.dumps({"Heater Firmware": "v2.1.0"}))
    assert c._ingestion.metadata["Heater Firmware"] == "v2.1.0"
    c.on_metadata_contribution("not json")  # malformed -> must not raise
    c.on_metadata_contribution("[1, 2]")  # valid JSON, non-dict -> ignored
    assert "Heater Firmware" in c._ingestion.metadata
    c.stop_logging(generate_report=False)


def test_on_data_contribution_appends_row_with_step_context(tmp_path):
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.on_data_contribution(json.dumps({"Temperature (C)": 64.5}))
    e = c._ingestion.entries[-1]
    assert e["Temperature (C)"] == 64.5
    assert e["step_idx"] == 1
    assert e["step_id"] == "row-uuid"
    c.on_data_contribution("not json")  # malformed -> must not raise
    assert len(c._ingestion.entries) == 1
    c.stop_logging(generate_report=False)


def test_contribution_handlers_noop_without_active_run():
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_immediate
    )
    c.on_metadata_contribution(json.dumps({"k": "v"}))  # must not raise
    c.on_data_contribution(json.dumps({"k": 1}))  # must not raise


def test_report_failure_callback_silent_when_report_not_requested(tmp_path):
    failures = []
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0,
        flush_scheduler=_immediate,
        report_failure_callback=lambda *failure: failures.append(failure),
    )
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    c._on_step_started(_step_started_event(_FakeRow()))
    c.stop_logging(generate_report=False)  # user declined -> no failure notice
    assert failures == []


# --- each stopped run is written on its own, whatever starts meanwhile ------


def _capacitance(value, instrument_time_us=1):
    return json.dumps(
        {
            "capacitance": f"{value}pF",
            "voltage": "100V",
            "instrument_time_us": instrument_time_us,
            "reception_time": 2,
        }
    )


@pytest.fixture
def media_bucket(monkeypatch):
    from pluggable_protocol_tree.services.logging import controller as ctrl_mod

    fake_globals = {}
    monkeypatch.setattr(ctrl_mod, "app_globals", fake_globals)

    return fake_globals


@pytest.fixture
def delayed(media_bucket):
    """A controller whose stopped runs wait in ``runs`` until flushed."""
    runs = []
    controller = ProtocolLoggingController(
        settling_provider=lambda: 3.0, flush_scheduler=runs.append
    )

    yield controller, runs

    L.clear_active_logger()


def _run_folder(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()

    return folder


def _start_with_reading(controller, folder, value):
    controller.start_logging(_ctx(folder), n_steps=1, preview_mode=False)
    controller._on_step_started(_step_started_event(_FakeRow()))
    controller.on_actuation(json.dumps({"channels": [5]}))
    controller.on_capacitance(_capacitance(value))


def _written_column(folder, column):
    (json_path,) = (folder / "data").glob("data_*.json")
    payload = json.loads(json_path.read_text())

    return payload["data"][payload["columns"].index(column)]


def test_run_started_while_settling_keeps_both_logs(tmp_path, delayed):
    c, runs = delayed
    first = _run_folder(tmp_path, "first")
    second = _run_folder(tmp_path, "second")

    _start_with_reading(c, first, 10)
    c.stop_logging(generate_report=False)
    _start_with_reading(c, second, 20)

    # The first run's timer fires in the middle of the second run.
    runs[0].flush()
    assert L.get_active_logger() is c

    c.on_capacitance(_capacitance(21))
    c.stop_logging(generate_report=False)
    runs[1].flush()

    assert _written_column(first, "Capacitance (pF)") == [10.0]
    assert _written_column(second, "Capacitance (pF)") == [20.0, 21.0]
    assert L.get_active_logger() is None


def test_run_started_while_settling_leaves_captures_with_their_run(
    tmp_path, delayed, media_bucket
):
    c, runs = delayed
    _start_with_reading(c, _run_folder(tmp_path, "first"), 10)
    capture = tmp_path / "video.mkv"
    capture.write_bytes(b"")
    c.stop_logging(generate_report=False)
    media_bucket["media_captures"] = [
        json.dumps({"path": capture.as_posix(), "type": "video"})
    ]

    _start_with_reading(c, _run_folder(tmp_path, "second"), 20)
    runs[0].flush()

    assert len(runs[0].ingestion.media["video"]) == 1
    assert c._ingestion.media["video"] == []


def test_preview_started_while_settling_keeps_the_log(tmp_path, delayed):
    c, runs = delayed
    _start_with_reading(c, tmp_path, 10)
    c.stop_logging(generate_report=False)

    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=True)
    c.on_capacitance(_capacitance(99))
    c.stop_logging()
    runs[0].flush()

    assert _written_column(tmp_path, "Capacitance (pF)") == [10.0]


def test_run_started_before_the_last_one_was_stopped_saves_it(tmp_path, delayed):
    """A joined laptop can start a run while the end-of-run dialogs of the
    last one are still open."""
    c, _runs = delayed
    first = _run_folder(tmp_path, "first")
    second = _run_folder(tmp_path, "second")
    _start_with_reading(c, first, 10)
    first_run = c.current_run()

    _start_with_reading(c, second, 20)
    c.close()

    assert c.current_run() is not first_run
    assert _written_column(first, "Capacitance (pF)") == [10.0]
    assert _written_column(second, "Capacitance (pF)") == [20.0]


def test_detached_run_gets_nothing_from_the_next_runs_start_hooks(tmp_path, delayed):
    c, _runs = delayed
    _start_with_reading(c, tmp_path, 10)
    ended_run = c.current_run()

    c.detach_last_run()
    assert L.get_active_logger() is None

    c.on_capacitance(_capacitance(99))
    c.on_metadata_contribution(json.dumps({"Next Run": "yes"}))
    # The ended run's prompt is answered before the next run logs.
    c.stop_logging(run_log=ended_run)
    c.close()

    assert _written_column(tmp_path, "Capacitance (pF)") == [10.0]
    assert "Next Run" not in ended_run.metadata


def test_stopping_an_ended_run_leaves_the_newer_one_logging(tmp_path, delayed):
    c, runs = delayed
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    first_run = c.current_run()
    c.start_logging(_ctx(tmp_path), n_steps=1, preview_mode=False)
    second_run = c.current_run()

    c.stop_logging(run_log=first_run)
    # A run that logged nothing, such as a preview, has None for its token.
    c.stop_logging(run_log=None)
    assert c.current_run() is second_run
    assert runs == []

    c.stop_logging(run_log=second_run, generate_report=False)
    assert c.current_run() is None
    assert len(runs) == 1

    c.close()


def test_close_writes_a_settling_run_once(tmp_path, delayed):
    c, runs = delayed
    reported = []
    c.completion_callback = reported.append
    _start_with_reading(c, tmp_path, 10)
    c.stop_logging(generate_report=True)

    c.close()
    runs[0].flush()

    assert _written_column(tmp_path, "Capacitance (pF)") == [10.0]
    assert len(c.all_report_paths) == 1
    assert reported == []


def test_close_waits_for_a_run_being_written(tmp_path, delayed, monkeypatch):
    c, runs = delayed
    writing = threading.Event()
    write = LoggingPersistence.write_data_files

    def _slow_write(*args):
        writing.set()
        threading.Event().wait(0.2)

        return write(*args)

    monkeypatch.setattr(LoggingPersistence, "write_data_files", _slow_write)
    _start_with_reading(c, tmp_path, 10)
    c.stop_logging(generate_report=False)
    threading.Thread(target=runs[0].flush).start()
    assert writing.wait(5)

    c.close()

    assert _written_column(tmp_path, "Capacitance (pF)") == [10.0]


def test_run_is_written_at_once_when_the_flush_cannot_be_scheduled(tmp_path):
    def _broken_scheduler(run):
        raise RuntimeError("no timer")

    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0, flush_scheduler=_broken_scheduler
    )
    _start_with_reading(c, tmp_path, 10)
    c.stop_logging(generate_report=False)

    assert _written_column(tmp_path, "Capacitance (pF)") == [10.0]


# --- messages that arrive during the settling delay ------------------------


def test_late_readings_are_saved_but_stay_out_of_the_report(
    tmp_path, delayed, monkeypatch
):
    c, runs = delayed
    reported = {}

    def _build_html(**kwargs):
        reported.update(kwargs)

        return "<html></html>"

    monkeypatch.setattr(LoggingReport, "build_html", _build_html)
    _start_with_reading(c, tmp_path, 10)
    c.stop_logging()

    c.on_capacitance(_capacitance(99, instrument_time_us=9_000_000))
    c.on_data_contribution(json.dumps({"Temperature (C)": 64.5}))
    c.on_data_contribution(json.dumps({"PMT": 7, "step_idx": 1}))
    c.on_metadata_contribution(json.dumps({"Heater Firmware": "v2"}))
    runs[0].flush()

    # The row that names its step counts for it; the others for none.
    assert [e["step_idx"] for e in reported["entries"]] == [1, 1]
    assert [e.get("Capacitance (pF)") for e in reported["entries"]] == [10.0, None]
    assert reported["metadata"]["Heater Firmware"] == "v2"

    assert _written_column(tmp_path, "step_idx") == [1, 1, 0, 0]
    assert _written_column(tmp_path, "Capacitance (pF)") == [10.0, None, 99.0, None]
    assert _written_column(tmp_path, "Temperature (C)") == [None, None, None, 64.5]


def test_late_readings_stop_once_the_run_is_written(tmp_path, delayed):
    c, runs = delayed
    _start_with_reading(c, tmp_path, 10)
    c.stop_logging(generate_report=False)
    runs[0].flush()

    c.on_capacitance(_capacitance(99))

    assert L.get_active_logger() is None
    assert runs[0].ingestion.late_entries == []


# --- a failed data write is always reported --------------------------------


@pytest.mark.parametrize("generate_report", [True, False])
def test_failed_data_write_is_reported_as_not_saved(
    tmp_path, monkeypatch, generate_report
):
    def _disk_full(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(LoggingPersistence, "write_data_files", _disk_full)
    failures = []
    c = ProtocolLoggingController(
        settling_provider=lambda: 0.0,
        flush_scheduler=_immediate,
        report_failure_callback=lambda *failure: failures.append(failure),
    )
    _start_with_reading(c, tmp_path, 10)
    c.stop_logging(generate_report=generate_report)

    assert failures == [("disk full", False)]
