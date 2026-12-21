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
import threading

# Third-party imports.
import numpy as np

# Microdrop package imports.
from image_viewer.analysis.ai_controller import AiRoiController
from image_viewer.analysis.roi_batch import BATCH_RESULT, INSTANT_RESULT
from image_viewer.analysis.roi_controller import RoiAnalysisController
from image_viewer.analysis.roi_model import RoiAnalysisModel
from image_viewer.analysis.sam_detect import Candidate, SamRefiner
from image_viewer.analysis.sam_jobs import DETECT_RESULT, PICK_RESULT
from image_viewer.model import ImageViewerModel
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


# -- ROI batch ----------------------------------------------------------------


def test_stop_batch_is_a_no_op_when_idle():
    controller = RoiAnalysisController(
        viewer_model=ImageViewerModel(), analysis_model=RoiAnalysisModel()
    )
    results = controller.runner.results

    assert controller.stop_batch() is False
    assert controller.runner.results is results


def test_stop_batch_stops_it_and_discards_late_results_but_keeps_instant_ones():
    analysis = RoiAnalysisModel()
    controller = RoiAnalysisController(
        viewer_model=ImageViewerModel(), analysis_model=analysis
    )
    late = {"path": "f1.png", "stats": {}, "error": ""}
    instant = {"path": "f1.png", "stats": {}, "error": ""}
    old_results = controller.runner.results
    old_results.put((BATCH_RESULT, late))
    old_results.put((INSTANT_RESULT, instant))
    analysis.batch_running = True
    controller._pending_export = True

    assert controller.stop_batch() is True
    assert analysis.batch_running is False
    assert controller._pending_export is False
    assert analysis.progress_text == "ROI stats stopped"
    assert controller.runner.results.get_nowait() == (INSTANT_RESULT, instant)

    old_results.put((BATCH_RESULT, late))
    controller.drain_results()

    assert analysis.batch_done == 0
