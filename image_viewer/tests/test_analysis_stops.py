# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for stopping analysis work from outside, without its toggles:
drift tracking, a ROI batch, an AI pick and a Detect all."""

# Standard library imports.
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

# Third-party imports.
import numpy as np
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from image_viewer.analysis import ai_controller, roi_batch, roi_controller
from image_viewer.analysis.ai_controller import AiRoiController
from image_viewer.analysis.roi_batch import BATCH_RESULT
from image_viewer.analysis.roi_compute import ROI_SHAPE_KEYS
from image_viewer.analysis.roi_controller import RoiAnalysisController
from image_viewer.analysis.roi_model import Roi, RoiAnalysisModel
from image_viewer.analysis.sam_detect import Candidate, SamRefiner
from image_viewer.analysis.sam_jobs import DETECT_RESULT, PICK_RESULT, TRACK_FINISHED
from image_viewer.model import ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences
from image_viewer.tests.test_ai_tracking_lifecycle import (
    _FakeSamRefiner,
    _patch_rim_frames,
    _patch_sam_frames,
)


class _BlockingRefiner(SamRefiner):
    """Holds a job in ``prepare`` until released, so it counts as running."""

    def traits_init(self):
        self.started = threading.Event()
        self.release = threading.Event()

    def clear_cache(self):
        pass

    def prepare(self, image_id, gray_u8):
        self.started.set()
        self.release.wait(timeout=5)

    def segment_point(self, image_id, x_full, y_full):
        return None


def _ai_controller():
    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()

    return AiRoiController(viewer_model=viewer, analysis_model=analysis), analysis


def _candidate():
    return Candidate(
        polygon=[20.0, 25.0, 30.0, 25.0, 30.0, 35.0],
        ellipse=[25.0, 30.0, 6.0, 6.0, 0.0],
    )


def _start_blocked_sam_job(controller, analysis, running_trait):
    """Launch a pick held in its encode, marked as ``running_trait``."""
    refiner = _BlockingRefiner()
    controller.runner.pick(refiner, "f1.png", np.zeros((8, 8), dtype=np.uint8), 4, 4)

    assert refiner.started.wait(timeout=5)

    setattr(analysis, running_trait, True)

    return refiner, controller.runner._thread


# -- drift tracking -------------------------------------------------------


def test_stop_drift_tracking_is_a_no_op_when_idle():
    controller, analysis = _ai_controller()

    assert controller.stop_drift_tracking() is False
    assert analysis.progress_text == ""


def test_stop_drift_tracking_stops_sam_track_and_discards_its_frames(monkeypatch):
    _patch_sam_frames(monkeypatch)
    controller, analysis = _ai_controller()
    steps = [("f1.png", 1.0, {}, set()), ("f2.png", 2.0, {}, set())]
    analysis.ai_track_running = True
    controller.runner.track(_FakeSamRefiner(), steps, {"a": (10.0, 10.0)}, 0, 100)
    controller.runner._thread.join(timeout=5)

    assert controller.stop_drift_tracking() is True
    assert analysis.ai_track_running is False
    assert controller.runner.track_running is False

    controller.drain_results()

    assert analysis.ai_track_done == 0
    assert analysis.progress_text == "Tracking stopped"


def test_stop_drift_tracking_stops_rim_trace_and_discards_its_frames(monkeypatch):
    _patch_rim_frames(monkeypatch)
    controller, analysis = _ai_controller()
    steps = [("f1.png", 1.0, {}, set())]
    starts = {"a": ("ellipse", [50.0, 50.0, 25.0, 25.0, 0.0])}
    analysis.ai_track_running = True
    controller.rim_runner.track(steps, starts, 10, 200)
    controller.rim_runner._thread.join(timeout=5)

    assert controller.stop_drift_tracking() is True
    assert controller.rim_runner.track_running is False

    controller.drain_results()

    assert analysis.ai_track_done == 0
    assert analysis.ai_track_running is False


# -- AI pick and Detect all -----------------------------------------------


def test_cancel_ai_pick_and_detect_all_are_no_ops_when_idle():
    controller, analysis = _ai_controller()
    results = controller.runner.results

    assert controller.cancel_ai_pick() is False
    assert controller.cancel_detect_all() is False
    assert controller.runner.results is results


def test_cancel_ai_pick_stops_the_pick_and_drops_its_late_result():
    controller, analysis = _ai_controller()
    refiner, worker = _start_blocked_sam_job(controller, analysis, "ai_pick_running")
    old_results = controller.runner.results

    # A Detect all is not running: cancelling it leaves the pick alone.
    assert controller.cancel_detect_all() is False
    assert controller.runner.results is old_results
    assert analysis.ai_pick_running is True

    assert controller.cancel_ai_pick() is True
    assert analysis.ai_pick_running is False

    refiner.release.set()
    worker.join(timeout=5)
    old_results.put((PICK_RESULT, {"image_id": "f1.png", "candidate": _candidate()}))
    controller.drain_results()

    # Handling the result would have said "AI ROI added".
    assert analysis.progress_text == "AI pick stopped"


def test_cancel_detect_all_stops_the_sweep_and_drops_its_late_candidates():
    controller, analysis = _ai_controller()
    refiner, worker = _start_blocked_sam_job(controller, analysis, "ai_detect_running")
    old_results = controller.runner.results

    # An AI pick is not running: cancelling it leaves the sweep alone.
    assert controller.cancel_ai_pick() is False
    assert controller.runner.results is old_results
    assert analysis.ai_detect_running is True

    assert controller.cancel_detect_all() is True
    assert analysis.ai_detect_running is False

    refiner.release.set()
    worker.join(timeout=5)
    old_results.put(
        (
            DETECT_RESULT,
            {"image_id": "f1.png", "capture_time": 1.0, "candidates": [_candidate()]},
        )
    )
    controller.drain_results()

    assert analysis.ai_candidates == []
    assert analysis.progress_text == "AI detect stopped"


def test_drained_pick_and_detect_results_clear_their_running_flags():
    controller, analysis = _ai_controller()
    analysis.trait_set(ai_pick_running=True, ai_detect_running=True)

    controller._handle_result(PICK_RESULT, {"image_id": "", "candidate": None})
    controller._handle_result(
        DETECT_RESULT, {"image_id": "", "capture_time": 0.0, "candidates": []}
    )

    assert analysis.ai_pick_running is False
    assert analysis.ai_detect_running is False


def test_pick_completion_follows_the_accept_event():
    controller, analysis = _ai_controller()
    analysis.ai_pick_running = True
    events = []
    analysis.observe(lambda event: events.append("accepted"), "ai_rois_accepted")
    analysis.observe(lambda event: events.append(event.new), "ai_pick_running")
    controller.runner.results.put(
        (PICK_RESULT, {"image_id": "f1.png", "candidate": _candidate()})
    )

    controller.drain_results()

    assert events == ["accepted", False]


def test_detect_completion_exposes_the_applied_candidates_and_anchor():
    controller, analysis = _ai_controller()
    analysis.ai_detect_running = True
    candidates = [_candidate()]
    observed = []
    analysis.observe(
        lambda event: observed.append(
            (event.new, list(analysis.ai_candidates), controller._detect_anchor)
        ),
        "ai_detect_running",
    )
    controller.runner.results.put(
        (DETECT_RESULT, {"capture_time": 42.0, "candidates": candidates})
    )

    controller.drain_results()

    assert observed == [(False, candidates, 42.0)]


@pytest.mark.parametrize("from_rim_tracer", [False, True])
def test_track_completion_follows_the_status_update(from_rim_tracer):
    controller, analysis = _ai_controller()
    runner = controller.rim_runner if from_rim_tracer else controller.runner
    runner.track_running = True
    analysis.ai_track_running = True
    observed = []
    analysis.observe(
        lambda event: observed.append(analysis.ai_track_running), "progress_text"
    )

    controller._handle_result(TRACK_FINISHED, {"frames_done": 1}, from_rim_tracer)

    assert observed == [True]
    assert runner.track_running is False
    assert analysis.ai_track_running is False


@pytest.mark.parametrize(
    "kind, running_trait",
    [(PICK_RESULT, "ai_pick_running"), (DETECT_RESULT, "ai_detect_running")],
)
def test_result_application_failure_still_clears_the_running_flag(kind, running_trait):
    controller, analysis = _ai_controller()
    setattr(analysis, running_trait, True)
    controller.runner.results.put((kind, {}))

    controller.drain_results()

    assert getattr(analysis, running_trait) is False


class _FailingRefiner(_BlockingRefiner):
    """Fails its encode once released, so the job ends in AI_FAILED."""

    def prepare(self, image_id, gray_u8):
        super().prepare(image_id, gray_u8)

        raise RuntimeError("encode failed")


def _launchable_ai_controller(monkeypatch, refiner):
    """An AI controller whose launchers run against ``refiner`` on a
    shown 8x8 frame, with no model download gate."""
    controller, analysis = _ai_controller()
    monkeypatch.setattr(controller, "_ensure_model_ready", lambda: True)
    monkeypatch.setattr(
        controller, "_refiner_for_current_model", lambda settings=None: refiner
    )
    controller.viewer_model.trait_set(
        current_path="f1.png", array=np.zeros((8, 8), dtype=np.uint16)
    )

    return controller, analysis


def _finish_job(controller, refiner):
    """Release ``refiner``'s held job, wait for it and drain its result."""
    worker = controller.runner._thread
    refiner.release.set()
    worker.join(timeout=5)
    controller.drain_results()


def _flags(analysis):
    return analysis.ai_pick_running, analysis.ai_detect_running


def test_pick_completion_keeps_a_pick_launched_by_an_accept_observer_running(
    monkeypatch,
):
    refiner = _BlockingRefiner()
    controller, analysis = _launchable_ai_controller(monkeypatch, refiner)
    analysis.ai_pick_running = True
    analysis.observe(
        lambda event: setattr(analysis, "canvas_ai_pick", (4.0, 4.0)),
        "ai_rois_accepted",
    )

    try:
        controller._handle_result(
            PICK_RESULT, {"image_id": "f1.png", "candidate": _candidate()}
        )

        assert refiner.started.wait(timeout=5)
        assert analysis.ai_pick_running is True
    finally:
        if controller.runner._thread is not None:
            _finish_job(controller, refiner)


def test_pick_launch_sets_its_flag_until_the_result_drains(monkeypatch):
    refiner = _BlockingRefiner()
    controller, analysis = _launchable_ai_controller(monkeypatch, refiner)

    analysis.canvas_ai_pick = (4.0, 4.0)

    assert refiner.started.wait(timeout=5)
    assert _flags(analysis) == (True, False)

    _finish_job(controller, refiner)

    assert _flags(analysis) == (False, False)
    assert analysis.progress_text == "No droplet found there"


def test_detect_launch_sets_its_flag_until_its_failure_drains(monkeypatch):
    refiner = _FailingRefiner()
    controller, analysis = _launchable_ai_controller(monkeypatch, refiner)

    analysis.ai_detect_button = True

    assert refiner.started.wait(timeout=5)
    assert _flags(analysis) == (False, True)

    _finish_job(controller, refiner)

    assert _flags(analysis) == (False, False)
    assert analysis.progress_text.startswith("AI detect failed")


def test_pick_failure_clears_the_pick_flag(monkeypatch):
    refiner = _FailingRefiner()
    controller, analysis = _launchable_ai_controller(monkeypatch, refiner)

    analysis.canvas_ai_pick = (4.0, 4.0)

    assert refiner.started.wait(timeout=5)
    assert analysis.ai_pick_running is True

    _finish_job(controller, refiner)

    assert analysis.ai_pick_running is False
    assert analysis.progress_text.startswith("AI pick failed")


def test_a_launch_that_raises_leaves_no_running_flag(monkeypatch):
    controller, analysis = _launchable_ai_controller(monkeypatch, _BlockingRefiner())

    def broken_warp(array, perspective):
        raise ValueError("bad perspective")

    monkeypatch.setattr(ai_controller, "warp_frame", broken_warp)

    with pytest.raises(ValueError):
        controller._on_canvas_ai_pick(SimpleNamespace(new=(4.0, 4.0)))

    with pytest.raises(ValueError):
        controller._on_detect(None)

    assert _flags(analysis) == (False, False)
    assert controller.cancel_ai_pick() is False
    assert controller.cancel_detect_all() is False


def test_a_runner_that_fails_to_launch_leaves_no_running_flag(monkeypatch):
    controller, analysis = _launchable_ai_controller(monkeypatch, _BlockingRefiner())

    def broken_launch(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(controller.runner, "pick", broken_launch)
    monkeypatch.setattr(controller.runner, "detect_all", broken_launch)

    with pytest.raises(RuntimeError):
        controller._on_canvas_ai_pick(SimpleNamespace(new=(4.0, 4.0)))

    with pytest.raises(RuntimeError):
        controller._on_detect(None)

    assert _flags(analysis) == (False, False)


def _broken_launch(*args, **kwargs):
    raise RuntimeError("can't start new thread")


def _add_roi_with_later_frame(controller, analysis, monkeypatch):
    analysis.session.rois.append(
        Roi(roi_id="a", name="a", kind="ellipse", geometry=[4.0, 4.0, 2.0, 2.0, 0.0])
    )
    monkeypatch.setattr(controller, "_later_frames", lambda: [("f2.png", 2.0)])


@pytest.mark.parametrize(
    "runner_name, method, handler",
    [
        ("runner", "pick", "_on_canvas_ai_pick"),
        ("runner", "detect_all", "_on_detect"),
        ("runner", "track", "_on_track"),
        ("rim_runner", "track", "_on_trace_rims"),
    ],
)
def test_a_failed_launch_leaves_no_status_text(
    monkeypatch, runner_name, method, handler
):
    controller, analysis = _launchable_ai_controller(monkeypatch, _BlockingRefiner())
    _add_roi_with_later_frame(controller, analysis, monkeypatch)
    monkeypatch.setattr(getattr(controller, runner_name), method, _broken_launch)

    with pytest.raises(RuntimeError):
        getattr(controller, handler)(SimpleNamespace(new=(4.0, 4.0)))

    assert analysis.progress_text == ""
    assert analysis.ai_track_running is False


@pytest.mark.parametrize(
    "runner_name, handler",
    [
        ("runner", "_on_canvas_ai_pick"),
        ("runner", "_on_detect"),
        ("runner", "_on_track"),
        ("rim_runner", "_on_trace_rims"),
    ],
)
def test_thread_start_failure_leaves_the_runner_idle(monkeypatch, runner_name, handler):
    controller, analysis = _launchable_ai_controller(monkeypatch, _BlockingRefiner())
    _add_roi_with_later_frame(controller, analysis, monkeypatch)
    runner = getattr(controller, runner_name)
    launch = getattr(controller, handler)
    event = SimpleNamespace(new=(4.0, 4.0))
    retry = []

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", _broken_launch)

        with pytest.raises(RuntimeError, match="can't start new thread"):
            launch(event)

    assert controller.stop_drift_tracking() is False
    assert runner.track_running is False
    assert runner.active is False
    assert runner._thread is None
    assert _flags(analysis) == (False, False)
    assert analysis.ai_track_running is False
    assert analysis.progress_text == ""

    monkeypatch.setattr(threading.Thread, "start", lambda thread: retry.append(thread))
    launch(event)

    assert len(retry) == 1


_RELAUNCHES = [
    ("canvas_ai_pick", (4.0, 4.0), "ai_pick_running", "pick", "_on_canvas_ai_pick"),
    ("ai_detect_button", True, "ai_detect_running", "detect_all", "_on_detect"),
]


@pytest.mark.parametrize("trigger, value, flag, method, handler", _RELAUNCHES)
def test_a_relaunch_keeps_its_flag_true_throughout(
    monkeypatch, trigger, value, flag, method, handler
):
    refiner = _BlockingRefiner()
    controller, analysis = _launchable_ai_controller(monkeypatch, refiner)
    setattr(analysis, trigger, value)
    changes = []
    analysis.observe(lambda event: changes.append(event.new), flag)

    getattr(controller, handler)(SimpleNamespace(new=(5.0, 5.0)))

    assert changes == []
    assert getattr(analysis, flag) is True

    refiner.release.set()


@pytest.mark.parametrize("trigger, value, flag, method, handler", _RELAUNCHES)
def test_a_relaunch_that_raises_clears_its_flag_and_text(
    monkeypatch, trigger, value, flag, method, handler
):
    refiner = _BlockingRefiner()
    controller, analysis = _launchable_ai_controller(monkeypatch, refiner)
    setattr(analysis, trigger, value)

    assert getattr(analysis, flag) is True

    monkeypatch.setattr(controller.runner, method, _broken_launch)

    with pytest.raises(RuntimeError):
        getattr(controller, handler)(SimpleNamespace(new=(5.0, 5.0)))

    assert _flags(analysis) == (False, False)
    assert analysis.progress_text == ""

    refiner.release.set()


def test_track_launch_supersedes_a_pick_and_runs_until_it_finishes(monkeypatch):
    _patch_sam_frames(monkeypatch)
    blocked = _BlockingRefiner()
    controller, analysis = _launchable_ai_controller(monkeypatch, blocked)
    analysis.session.rois.append(
        Roi(roi_id="a", name="a", kind="ellipse", geometry=[4.0, 4.0, 2.0, 2.0, 0.0])
    )
    monkeypatch.setattr(controller, "_later_frames", lambda: [("f2.png", 2.0)])

    analysis.canvas_ai_pick = (4.0, 4.0)

    assert blocked.started.wait(timeout=5)
    assert analysis.ai_pick_running is True

    pick_worker = controller.runner._thread
    monkeypatch.setattr(
        controller,
        "_refiner_for_current_model",
        lambda settings=None: _FakeSamRefiner(),
    )

    analysis.ai_track_button = True

    assert _flags(analysis) == (False, False)
    assert analysis.ai_track_running is True

    blocked.release.set()
    pick_worker.join(timeout=5)
    controller.runner._thread.join(timeout=5)
    controller.drain_results()

    assert analysis.ai_track_running is False
    assert analysis.progress_text.startswith("Drift tracking done")


# -- ROI batch ----------------------------------------------------------------


def test_stop_batch_is_a_no_op_when_idle():
    controller = RoiAnalysisController(
        viewer_model=ImageViewerModel(), analysis_model=RoiAnalysisModel()
    )
    results = controller.runner.results

    assert controller.stop_batch() is False
    assert controller.runner.results is results


def _roi_controller():
    analysis = RoiAnalysisModel()
    controller = RoiAnalysisController(
        viewer_model=ImageViewerModel(), analysis_model=analysis
    )

    return controller, analysis


#: The cache key of ROI "r1" on f1.png as the instant tests dispatch it.
_INSTANT_KEY = ("f1.png", 0.0, "r1", "box", (), ())


def _measured(roi_id, mean=1.0):
    return {"path": "f1.png", "stats": {roi_id: {"mean": mean}}, "error": ""}


def _block_instant_computes(monkeypatch):
    """Hold every instant compute until the returned event is set."""
    release = threading.Event()

    def blocked_compute(path, rois, *correction):
        release.wait(timeout=5)

        return _measured("r1")

    monkeypatch.setattr(roi_batch, "compute_image_stats", blocked_compute)

    return release


def _drain_until_measured(controller, key, timeout_s=2.0):
    deadline = time.monotonic() + timeout_s

    while time.monotonic() < deadline:
        controller.drain_results()

        if key in controller.session.stats:
            return True

        time.sleep(0.01)

    return False


def test_stop_batch_stops_it_and_discards_late_results():
    controller, analysis = _roi_controller()
    late = {"path": "f1.png", "stats": {}, "error": ""}
    old_results = controller.runner.results
    analysis.batch_running = True
    controller._pending_export = True

    assert controller.stop_batch() is True
    assert analysis.batch_running is False
    assert controller._pending_export is False
    assert analysis.progress_text == "ROI stats stopped"

    old_results.put((BATCH_RESULT, late))
    controller.drain_results()

    assert analysis.batch_done == 0


def test_stop_batch_keeps_batch_results_queued_before_the_stop():
    controller, analysis = _roi_controller()
    controller._dispatched_keys[("f1.png", "r1")] = ("k1",)
    controller.runner.results.put((BATCH_RESULT, _measured("r1")))
    analysis.batch_running = True

    assert controller.stop_batch() is True
    assert controller.session.stats == {("k1",): {"mean": 1.0}}


def test_stop_batch_keeps_an_instant_result_still_computing(monkeypatch):
    controller, analysis = _roi_controller()
    release = _block_instant_computes(monkeypatch)
    controller._dispatched_keys[("f1.png", "r1")] = _INSTANT_KEY
    analysis.batch_running = True
    controller.runner.compute_single("f1.png", {"r1": ("box", ())}, ())

    assert controller.stop_batch() is True

    release.set()

    assert _drain_until_measured(controller, _INSTANT_KEY)


def test_clear_stats_stops_the_batch_and_drops_its_queued_results():
    controller, analysis = _roi_controller()
    controller._dispatched_keys[("f1.png", "r1")] = ("k1",)
    controller.session.stats = {("k0",): {"mean": 0.0}}
    old_results = controller.runner.results
    old_results.put((BATCH_RESULT, _measured("r1")))
    analysis.batch_running = True
    controller._pending_export = True

    controller.clear_stats()
    old_results.put((BATCH_RESULT, _measured("r1")))
    controller.drain_results()

    assert controller.session.stats == {}
    assert analysis.batch_running is False
    assert analysis.batch_done == 0
    assert controller._pending_export is False
    assert controller._dispatched_keys == {}


def test_clear_stats_drops_an_instant_result_still_computing(monkeypatch):
    controller, analysis = _roi_controller()
    release = _block_instant_computes(monkeypatch)
    controller._dispatched_keys[("f1.png", "r1")] = _INSTANT_KEY
    controller.runner.compute_single("f1.png", {"r1": ("box", ())}, ())

    controller.clear_stats()

    # A re-dispatch of the same pair must not pick up the stale result.
    controller._dispatched_keys[("f1.png", "r1")] = _INSTANT_KEY
    release.set()

    assert not _drain_until_measured(controller, _INSTANT_KEY, timeout_s=0.5)


def _wait_for(condition, timeout_s=5.0):
    deadline = time.monotonic() + timeout_s

    while not condition():
        assert time.monotonic() < deadline, "timed out"

        time.sleep(0.01)


def _controller_with_held_instant(tmp_path, monkeypatch):
    """A controller on one image with a drawn ROI whose instant compute is
    held until the returned event is set; other geometries compute at
    once. Each stat's mean is the x its geometry was measured at."""
    image = tmp_path / "a_2026_07_20-10_00_00_raw.png"
    image.write_bytes(b"")
    release = threading.Event()

    def fake_compute(path, rois, *correction):
        ((roi_id, (_kind, geometry)),) = rois.items()

        if geometry[0] == 10.0:
            release.wait(timeout=5)

        stats = {name: 0.0 for name in ROI_SHAPE_KEYS}
        stats["mean"] = geometry[0]

        return {"path": path, "stats": {roi_id: stats}, "error": None}

    monkeypatch.setattr(roi_batch, "compute_image_stats", fake_compute)
    # In-memory preferences: nothing stored may leak into other tests.
    controller = RoiAnalysisController(
        viewer_model=ImageViewerModel(
            preferences=ImageViewerPreferences(preferences=Preferences())
        ),
        analysis_model=RoiAnalysisModel(),
    )
    controller.viewer_model.trait_set(paths=[image], current_path=str(image))
    controller.analysis_model.canvas_roi_created = (
        "ellipse",
        [10.0, 10.0, 5.0, 5.0, 0.0],
    )

    return controller, controller.session.rois[0], str(image), release


def test_an_instant_result_for_old_geometry_never_overwrites_the_batch(
    tmp_path, monkeypatch
):
    controller, roi, image, release = _controller_with_held_instant(
        tmp_path, monkeypatch
    )
    analysis = controller.analysis_model

    analysis.canvas_roi_edited = (roi.roi_id, [30.0, 10.0, 5.0, 5.0, 0.0])
    # Drop the edit's own instant result: the batch does the measuring.
    _wait_for(lambda: not controller.runner.instant_results.empty())
    controller.runner.instant_results.get_nowait()
    controller._start_batch()

    def batch_done():
        controller.drain_results()

        return not analysis.batch_running

    _wait_for(batch_done)
    key = controller.session.cache_key(image, roi)

    assert controller.session.stats[key]["mean"] == 30.0

    release.set()
    _wait_for(lambda: not controller.runner.instant_results.empty())
    controller.drain_results()

    assert controller.session.stats[key]["mean"] == 30.0


def test_an_instant_result_for_unchanged_geometry_survives_a_batch_stop(
    tmp_path, monkeypatch
):
    controller, roi, image, release = _controller_with_held_instant(
        tmp_path, monkeypatch
    )

    controller._start_batch()

    assert controller.stop_batch() is True

    release.set()
    key = controller.session.cache_key(image, roi)

    assert _drain_until_measured(controller, key)
    assert controller.session.stats[key]["mean"] == 10.0


def test_an_instant_result_for_an_overwritten_image_cannot_fill_the_new_key(
    tmp_path, monkeypatch
):
    controller, roi, image, release = _controller_with_held_instant(
        tmp_path, monkeypatch
    )
    old_key = controller.session.cache_key(image, roi)
    Path(image).write_bytes(b"new image")
    mtime = old_key[1] + 10
    os.utime(image, (mtime, mtime))
    new_key = controller.session.cache_key(image, roi)

    assert old_key[1] != new_key[1]
    assert old_key[2:] == new_key[2:]

    monkeypatch.setattr(controller.runner, "start", lambda *args: None)
    controller._start_batch()
    release.set()
    _wait_for(lambda: not controller.runner.instant_results.empty())
    controller.drain_results()

    assert new_key not in controller.session.stats


def _controller_with_idle_runner(monkeypatch):
    """A controller with one ROI and one image to measure, whose batches
    start but never compute."""
    controller, analysis = _roi_controller()
    controller.viewer_model.paths = [Path("f1.png")]
    analysis.session.rois.append(
        Roi(roi_id="r1", name="r1", kind="box", geometry=[4.0, 4.0, 2.0, 2.0, 0.0])
    )
    monkeypatch.setattr(controller, "_missing_work", lambda: [("f1.png", {}, ())])
    monkeypatch.setattr(controller.runner, "start", lambda *args: None)

    return controller, analysis


def test_batch_id_goes_up_on_each_start_from_idle(monkeypatch):
    controller, analysis = _controller_with_idle_runner(monkeypatch)
    ids_when_started = []

    def record_id_when_started(event):
        if event.new:
            ids_when_started.append(analysis.batch_id)

    analysis.observe(record_id_when_started, "batch_running")

    controller._start_batch()
    controller.stop_batch()
    controller._start_batch()

    assert ids_when_started == [1, 2]


def test_batch_id_stays_on_an_in_place_restart(monkeypatch):
    controller, analysis = _controller_with_idle_runner(monkeypatch)
    starts = []
    monkeypatch.setattr(controller.runner, "start", lambda *args: starts.append(args))
    controller._start_batch()

    controller._restart_batch_if_running()

    assert len(starts) == 2
    assert analysis.batch_id == 1


def test_stop_batch_with_a_stale_id_leaves_the_batch_running(monkeypatch):
    controller, analysis = _controller_with_idle_runner(monkeypatch)
    controller._start_batch()
    stale_id = analysis.batch_id
    controller.stop_batch()
    controller._start_batch()
    results = controller.runner.results

    assert controller.stop_batch(stale_id) is False
    assert analysis.batch_running is True
    assert controller.runner.results is results


@pytest.mark.parametrize("by_id", [True, False])
def test_stop_batch_stops_the_current_batch(monkeypatch, by_id):
    controller, analysis = _controller_with_idle_runner(monkeypatch)
    controller._start_batch()

    assert controller.stop_batch(analysis.batch_id if by_id else None) is True
    assert analysis.batch_running is False


def test_stop_batch_counts_and_logs_the_failures_it_absorbs(monkeypatch):
    controller, analysis = _roi_controller()
    warnings = []
    monkeypatch.setattr(roi_controller.logger, "warning", warnings.append)
    failed = {"path": "f1.png", "stats": {}, "error": "unreadable"}
    controller.runner.results.put((BATCH_RESULT, failed))
    analysis.batch_running = True

    assert controller.stop_batch() is True
    assert (analysis.batch_done, analysis.batch_failed) == (1, 1)
    assert warnings == ["ROI stats failed for f1.png: unreadable"]
