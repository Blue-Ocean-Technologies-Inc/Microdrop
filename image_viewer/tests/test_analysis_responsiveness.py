# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Focused regression tests for #1301 GUI-thread responsiveness:
serialized off-GUI persistence (coalescing, ordering, lifecycle flush),
time-budgeted AI/batch result draining, and lazy table stat lookups."""

# Standard library imports.
import threading
from types import SimpleNamespace

# Microdrop package imports.
from image_viewer.analysis import ai_controller, roi_controller, roi_table
from image_viewer.analysis.ai_controller import AiRoiController
from image_viewer.analysis.roi_batch import BATCH_FINISHED, BATCH_RESULT
from image_viewer.analysis.roi_controller import RoiAnalysisController
from image_viewer.analysis.roi_model import AnalysisSession, Roi, RoiAnalysisModel
from image_viewer.analysis.roi_store import (
    ANALYSIS_DIR_NAME,
    load_roi_stats,
    load_session,
    save_roi_stats,
    save_session,
    session_payload,
)
from image_viewer.analysis.sam_detect import Candidate
from image_viewer.analysis.sam_jobs import TRACK_FINISHED, TRACK_FRAME
from image_viewer.analysis.shape_descriptors import HU_ROOT_KEY
from image_viewer.analysis.store_writer import AsyncStoreWriter
from image_viewer.model import ImageViewerModel


def test_async_store_writer_coalesces_same_key_and_preserves_other_directories():
    writer = AsyncStoreWriter()
    started = threading.Event()
    release = threading.Event()
    written = []

    def slow_write(directory, payload):
        started.set()
        release.wait(timeout=5)
        written.append((str(directory), payload))

    def fast_write(directory, payload):
        written.append((str(directory), payload))

    writer.submit("config", "dir_a", slow_write, "first")
    assert started.wait(timeout=5)

    # While dir_a is in flight, queue two updates for dir_a and one for dir_b:
    # the two dir_a updates coalesce to "latest", while dir_b is preserved.
    writer.submit("config", "dir_a", fast_write, "stale")
    writer.submit("config", "dir_b", fast_write, "other")
    writer.submit("config", "dir_a", fast_write, "latest")

    assert writer.flush(timeout=0.01) is False

    release.set()
    assert writer.flush(timeout=5) is True

    assert written == [
        ("dir_a", "first"),
        ("dir_a", "latest"),
        ("dir_b", "other"),
    ]


def test_async_store_writer_recovers_after_writer_exception():
    writer = AsyncStoreWriter()
    recorded = []

    def failing(_directory, _payload):
        raise OSError("disk busy")

    def succeeding(directory, payload):
        recorded.append((str(directory), payload))

    writer.submit("config", "dir_a", failing, "bad")
    writer.submit("config", "dir_b", succeeding, "good")

    assert writer.flush(timeout=5) is True
    assert recorded == [("dir_b", "good")]


def test_track_finish_save_is_off_gui_thread_and_shutdown_flushes(
    tmp_path, monkeypatch
):
    exp_dir = tmp_path / "exp"
    exp_dir.mkdir()
    roi = Roi(
        roi_id="roi_1",
        name="ROI 1",
        kind="ellipse",
        geometry=[10.0, 10.0, 5.0, 5.0, 0.0],
        base_anchor=1.0,
    )
    save_session(exp_dir, AnalysisSession(rois=[roi]))

    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = RoiAnalysisController(viewer_model=viewer, analysis_model=analysis)
    viewer.browsed_directory = str(exp_dir)

    write_started = threading.Event()
    allow_write = threading.Event()
    writer_threads = []
    real_write = roi_controller.write_session_payload

    def gated_write(directory, payload):
        writer_threads.append(threading.current_thread())
        write_started.set()
        allow_write.wait(timeout=5)
        real_write(directory, payload)

    monkeypatch.setattr(roi_controller, "write_session_payload", gated_write)

    analysis.ai_track_running = True
    candidate = Candidate(
        polygon=[20.0, 25.0, 30.0, 25.0, 30.0, 35.0],
        ellipse=[25.0, 30.0, 6.0, 6.0, 0.0],
    )
    analysis.ai_roi_tracked = ("roi_1", 2.0, candidate)

    # Track finish queues the save without blocking the GUI thread.
    analysis.ai_track_running = False
    assert write_started.wait(timeout=5)
    assert writer_threads[0] is not threading.current_thread()

    allow_write.set()
    controller.shutdown()

    saved = load_session(exp_dir)
    assert 2.0 in saved.rois[0].overrides
    assert saved.rois[0].overrides[2.0] == [25.0, 30.0, 6.0, 6.0, 0.0]


def test_atomic_store_saves_leave_no_temp_files(tmp_path):
    roi = Roi(
        roi_id="roi_1",
        name="ROI 1",
        kind="ellipse",
        geometry=[10.0, 10.0, 5.0, 5.0, 0.0],
        base_anchor=1.0,
    )
    save_session(tmp_path, AnalysisSession(rois=[roi]))
    key = (
        str(tmp_path / "img.tif"),
        1.0,
        "roi_1",
        "ellipse",
        (10.0, 10.0, 5.0, 5.0, 0.0),
        (2, 4, 0, (), (), 100),
    )
    save_roi_stats(tmp_path, {key: {"mean": 12.5}})

    analysis_dir = tmp_path / ANALYSIS_DIR_NAME
    assert not list(analysis_dir.glob("*.tmp"))
    assert load_session(tmp_path).rois[0].roi_id == "roi_1"
    assert load_roi_stats(tmp_path)[key]["mean"] == 12.5


def test_session_payload_detaches_mutable_nested_traits():
    session = AnalysisSession()
    session.figure.initial_guesses = {"a": 1.5}
    session.perspective.source_quad = [
        (0.0, 0.0),
        (10.0, 0.0),
        (10.0, 10.0),
        (0.0, 10.0),
    ]
    session.perspective.target_quad = [
        (1.0, 1.0),
        (9.0, 1.0),
        (9.0, 9.0),
        (1.0, 9.0),
    ]

    payload = session_payload(session)

    # Later GUI edits on the live Traits objects must not mutate the snapshot.
    session.figure.initial_guesses["a"] = 99.0
    session.figure.initial_guesses["b"] = 2.0
    session.perspective.source_quad.append((5.0, 5.0))
    session.perspective.target_quad[0] = (42.0, 42.0)

    assert type(payload["figure"]["initial_guesses"]) is dict
    assert payload["figure"]["initial_guesses"] == {"a": 1.5}
    assert type(payload["perspective"]["source_quad"]) is list
    assert payload["perspective"]["source_quad"] == [
        (0.0, 0.0),
        (10.0, 0.0),
        (10.0, 10.0),
        (0.0, 10.0),
    ]
    assert type(payload["perspective"]["target_quad"]) is list
    assert payload["perspective"]["target_quad"] == [
        (1.0, 1.0),
        (9.0, 1.0),
        (9.0, 9.0),
        (1.0, 9.0),
    ]


def test_ai_drain_respects_time_budget_after_first_frame(monkeypatch):
    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)
    candidate = Candidate(
        polygon=[0.0, 0.0, 10.0, 0.0, 10.0, 10.0],
        ellipse=[5.0, 5.0, 5.0, 5.0, 0.0],
    )

    controller.runner.track_running = True
    analysis.ai_track_running = True

    for index in range(1, 4):
        controller.runner.results.put(
            (
                TRACK_FRAME,
                {
                    "capture_time": float(index),
                    "candidates": {"roi_1": candidate},
                    "rejected": {},
                    "done": index,
                    "total": 3,
                },
            )
        )

    controller.runner.results.put((TRACK_FINISHED, {"frames_done": 3, "total": 3}))

    # Simulate each frame exceeding the per-tick budget so only 1 drains per tick.
    clock = iter([0.0, 0.02, 0.02, 1.0, 1.02, 1.02, 2.0, 2.02, 2.02, 3.0])
    monkeypatch.setattr(
        ai_controller,
        "time",
        SimpleNamespace(monotonic=lambda: next(clock, 3.0)),
    )

    controller.drain_results()
    assert analysis.ai_track_done == 1
    assert controller.runner.track_running is True

    controller.drain_results()
    assert analysis.ai_track_done == 2
    assert controller.runner.track_running is True

    controller.drain_results()
    assert analysis.ai_track_done == 3
    assert controller.runner.track_running is True

    controller.drain_results()
    assert controller.runner.track_running is False
    assert analysis.ai_track_running is False


def test_roi_batch_drain_coalesces_progress_and_respects_time_budget(monkeypatch):
    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = RoiAnalysisController(viewer_model=viewer, analysis_model=analysis)
    analysis.batch_running = True
    analysis.batch_total = 3
    controller._batch_started = 0.5

    progress_updates = []
    analysis.observe(lambda event: progress_updates.append(event.new), "progress_text")

    for index in range(3):
        controller.runner.results.put(
            (BATCH_RESULT, {"path": f"f{index}.tif", "stats": {}, "error": ""})
        )

    controller.runner.results.put((BATCH_FINISHED, None))

    # Allow 2 results in tick 1, then stop on budget; tick 2 drains the rest.
    times = iter([0.0, 0.005, 0.02, 1.0, 1.005, 1.01, 1.02])
    monkeypatch.setattr(roi_controller.time, "monotonic", lambda: next(times, 1.02))

    controller.drain_results()
    assert analysis.batch_done == 2
    assert analysis.batch_running is True
    assert len(progress_updates) == 1

    controller.drain_results()
    assert analysis.batch_done == 3
    assert analysis.batch_running is False
    assert len(progress_updates) == 2


def test_roi_table_stat_texts_skips_uncached_and_short_circuits_reference():
    calls = []

    class _FakeSession:
        def __init__(self, stats):
            self.stats = stats

        def cache_key(self, path, roi, stat_cache):
            calls.append(path)
            return path

    roi = Roi(roi_id="roi_1", name="ROI 1", kind="ellipse")
    paths = [f"img_{index}.tif" for index in range(10)]

    # Uncached current image: never scans paths for shape_reference.
    empty_table = SimpleNamespace(
        _model=SimpleNamespace(session=_FakeSession({})),
        _cell_text=lambda stat, value: roi_table.RoiStatsTable._cell_text(
            None, stat, value
        ),
    )
    roi_table.RoiStatsTable._stat_texts(empty_table, roi, "img_5.tif", paths, {}, 1.0)
    assert calls == ["img_5.tif"]

    # Cached current image and cached paths[0]: stops at paths[0], never scans rest.
    calls.clear()
    droplet_stats = {"mean": 10.0, "count": 50, HU_ROOT_KEY: [0.1] * 7}
    cached_table = SimpleNamespace(
        _model=SimpleNamespace(
            session=_FakeSession(
                {"img_0.tif": droplet_stats, "img_5.tif": droplet_stats}
            )
        ),
        _cell_text=lambda stat, value: roi_table.RoiStatsTable._cell_text(
            None, stat, value
        ),
    )
    roi_table.RoiStatsTable._stat_texts(cached_table, roi, "img_5.tif", paths, {}, 1.0)
    assert calls == ["img_5.tif", "img_0.tif"]
