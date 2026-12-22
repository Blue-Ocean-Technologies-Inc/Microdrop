# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Regression tests for AI/rim tracking lifecycle, bounded-queue normal
stop vs explicit discard, and experiment-switch override flushing."""

# Standard library imports.
import queue
import threading
from types import SimpleNamespace

# Third-party imports.
import numpy as np

# Microdrop package imports.
from image_viewer.analysis import rim_jobs, sam_jobs
from image_viewer.analysis.ai_controller import AiRoiController
from image_viewer.analysis.consts import (
    RIM_GAP_SEARCH_PX,
    RIM_RAYS,
    RIM_SMOOTH_FRAMES,
)
from image_viewer.analysis.roi_controller import RoiAnalysisController
from image_viewer.analysis.roi_model import AnalysisSession, Roi, RoiAnalysisModel
from image_viewer.analysis.roi_store import load_session, save_session
from image_viewer.analysis.sam_detect import Candidate, SamRefiner
from image_viewer.model import ImageViewerModel


class _FakeSamRefiner:
    """Minimal stand-in for SamRefiner: no ONNX or disk I/O."""

    def prepare(self, image_id, gray_u8):
        pass

    def segment_point(self, image_id, x, y):
        return (x + 1.0, y, 20.0)


def _patch_sam_frames(monkeypatch, on_candidate=None):
    monkeypatch.setattr(
        sam_jobs.cv2,
        "imread",
        lambda path, flags: np.zeros((4, 4), dtype=np.uint8),
    )

    def make_candidate(detection, prompt):
        candidate = SimpleNamespace(ellipse=detection[:2], size=detection[2])

        if on_candidate is not None:
            on_candidate(detection, prompt)

        return candidate

    monkeypatch.setattr(sam_jobs, "candidate_from_detection", make_candidate)


def _patch_rim_frames(monkeypatch, on_trace=None):
    monkeypatch.setattr(
        rim_jobs,
        "_read_frame",
        lambda path, perspective: np.zeros((16, 16), dtype=np.uint8),
    )

    def fake_trace(
        image,
        chain,
        search_px,
        rim_width_px,
        after_gap=False,
        gap_search_px=RIM_GAP_SEARCH_PX,
    ):
        radii = np.full(RIM_RAYS, 25.0, dtype=np.float32)
        centre = (50.0, 50.0)
        good = np.ones(RIM_RAYS, dtype=bool)

        if on_trace is not None:
            on_trace()

        return radii, centre, good

    monkeypatch.setattr(rim_jobs, "trace_chain", fake_trace)


def test_experiment_switch_flushes_dirty_overrides_to_outgoing_directory_only(tmp_path):
    exp_a = tmp_path / "exp_a"
    exp_b = tmp_path / "exp_b"
    exp_a.mkdir()
    exp_b.mkdir()

    roi_a = Roi(
        roi_id="roi_a",
        name="ROI 1",
        kind="ellipse",
        geometry=[10.0, 10.0, 5.0, 5.0, 0.0],
        base_anchor=1.0,
    )
    roi_b = Roi(
        roi_id="roi_b",
        name="ROI B",
        kind="ellipse",
        geometry=[90.0, 90.0, 8.0, 8.0, 0.0],
        base_anchor=1.0,
    )
    save_session(exp_a, AnalysisSession(rois=[roi_a]))
    save_session(exp_b, AnalysisSession(rois=[roi_b]))

    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = RoiAnalysisController(viewer_model=viewer, analysis_model=analysis)

    viewer.browsed_directory = str(exp_a)
    candidate = Candidate(
        polygon=[20.0, 25.0, 30.0, 25.0, 30.0, 35.0],
        ellipse=[25.0, 30.0, 6.0, 6.0, 0.0],
    )
    analysis.ai_roi_tracked = ("roi_a", 2.0, candidate)

    assert controller._ai_config_dirty is True

    # Switching experiments must flush dirty overrides to exp_a (outgoing),
    # never overwriting exp_b (incoming).
    viewer.browsed_directory = str(exp_b)

    saved_a = load_session(exp_a)
    saved_b = load_session(exp_b)

    assert controller._ai_config_dirty is False
    assert 2.0 in saved_a.rois[0].overrides
    assert saved_a.rois[0].overrides[2.0] == [25.0, 30.0, 6.0, 6.0, 0.0]
    assert [roi.roi_id for roi in saved_b.rois] == ["roi_b"]
    assert saved_b.rois[0].overrides == {}


def test_flush_ai_config_does_not_write_to_incoming_when_outgoing_has_no_directory(
    tmp_path,
):
    exp_b = tmp_path / "exp_b"
    exp_b.mkdir()
    roi_b = Roi(
        roi_id="roi_b",
        name="ROI B",
        kind="ellipse",
        geometry=[90.0, 90.0, 8.0, 8.0, 0.0],
        base_anchor=1.0,
    )
    save_session(exp_b, AnalysisSession(rois=[roi_b]))

    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = RoiAnalysisController(viewer_model=viewer, analysis_model=analysis)

    # Unbacked outgoing session (directory == "") with dirty flag set.
    controller._ai_config_dirty = True
    viewer.browsed_directory = str(exp_b)

    saved_b = load_session(exp_b)

    assert controller._ai_config_dirty is False
    assert [roi.roi_id for roi in saved_b.rois] == ["roi_b"]


def test_sam_runner_keeps_track_running_until_gui_consumes_track_finished(monkeypatch):
    _patch_sam_frames(monkeypatch)
    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    steps = [("f1.png", 1.0, {}, set())]
    analysis.ai_track_running = True
    controller.runner.track(_FakeSamRefiner(), steps, {"a": (10.0, 10.0)}, 0, 100)
    controller.runner._thread.join(timeout=5)

    # Worker finished, but GUI has not drained TRACK_FINISHED yet.
    assert controller.runner.track_running is True

    # Replacing the queue (as pick/detect does) must clear ai_track_running
    # instead of leaving it stuck True.
    assert controller._stop_running_tracker(discard=True) is True
    assert controller.runner.track_running is False
    assert analysis.ai_track_running is False

    # Normal drain path clears both flags when TRACK_FINISHED is consumed.
    analysis.ai_track_running = True
    controller.runner.track(_FakeSamRefiner(), steps, {"a": (10.0, 10.0)}, 0, 100)
    controller.runner._thread.join(timeout=5)

    assert controller.runner.track_running is True

    controller.drain_results()

    assert controller.runner.track_running is False
    assert analysis.ai_track_running is False


def test_rim_runner_keeps_track_running_until_gui_consumes_track_finished(monkeypatch):
    _patch_rim_frames(monkeypatch)
    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    steps = [("f1.png", 1.0, {}, set())]
    starts = {"a": ("ellipse", [50.0, 50.0, 25.0, 25.0, 0.0])}
    analysis.ai_track_running = True
    controller.rim_runner.track(steps, starts, 10, 200)
    controller.rim_runner._thread.join(timeout=5)

    # Worker finished, but TRACK_FINISHED is still queued: track_running must
    # remain True so another tracker cannot start and get overwritten by it.
    assert controller.rim_runner.track_running is True
    assert controller._stop_running_tracker(discard=False) is True
    assert analysis.ai_track_running is True

    controller.drain_results()

    assert controller.rim_runner.track_running is False
    assert analysis.ai_track_running is False


def test_sam_track_preserves_completed_frame_on_normal_stop_when_queue_full(
    monkeypatch,
):
    second_done = threading.Event()
    calls = 0

    def on_candidate(_detection, _prompt):
        nonlocal calls
        calls += 1

        if calls == 2:
            second_done.set()

    _patch_sam_frames(monkeypatch, on_candidate=on_candidate)

    results = queue.Queue(maxsize=1)
    cancel = threading.Event()
    discarded = threading.Event()
    steps = [
        ("f1.png", 1.0, {}, set()),
        ("f2.png", 2.0, {}, set()),
        ("f3.png", 3.0, {}, set()),
    ]
    runner = sam_jobs.SamJobRunner()
    worker = threading.Thread(
        target=runner._run_track,
        args=(
            _FakeSamRefiner(),
            steps,
            {"a": (10.0, 10.0)},
            0,
            100,
            (),
            cancel,
            results,
            discarded,
        ),
        daemon=True,
    )
    worker.start()

    assert second_done.wait(timeout=5)

    # Frame 1 fills results (maxsize=1), so frame 2 blocks waiting to enqueue.
    # Normal stop (cancel only, not discarded) must preserve frame 2 and
    # report accurate counts.
    cancel.set()

    messages = []

    while True:
        kind, payload = results.get(timeout=5)
        messages.append((kind, payload))

        if kind == sam_jobs.TRACK_FINISHED:
            break

    worker.join(timeout=5)

    assert not worker.is_alive()

    track_frames = [
        payload for kind, payload in messages if kind == sam_jobs.TRACK_FRAME
    ]
    finish = messages[-1][1]

    assert [frame["capture_time"] for frame in track_frames[:2]] == [1.0, 2.0]
    assert [frame["done"] for frame in track_frames] == list(
        range(1, len(track_frames) + 1)
    )
    assert finish == {"frames_done": len(track_frames), "total": 3}


def test_sam_track_unblocks_on_explicit_discard_when_queue_full(monkeypatch):
    second_done = threading.Event()
    calls = 0

    def on_candidate(_detection, _prompt):
        nonlocal calls
        calls += 1

        if calls == 2:
            second_done.set()

    _patch_sam_frames(monkeypatch, on_candidate=on_candidate)

    results = queue.Queue(maxsize=1)
    cancel = threading.Event()
    discarded = threading.Event()
    steps = [
        ("f1.png", 1.0, {}, set()),
        ("f2.png", 2.0, {}, set()),
        ("f3.png", 3.0, {}, set()),
    ]
    runner = sam_jobs.SamJobRunner()
    worker = threading.Thread(
        target=runner._run_track,
        args=(
            _FakeSamRefiner(),
            steps,
            {"a": (10.0, 10.0)},
            0,
            100,
            (),
            cancel,
            results,
            discarded,
        ),
        daemon=True,
    )
    worker.start()

    assert second_done.wait(timeout=5)

    cancel.set()
    discarded.set()
    worker.join(timeout=5)

    assert not worker.is_alive()


def test_rim_track_preserves_frames_on_normal_stop_when_queue_full(monkeypatch):
    # Frame (half + 1) emits frame 1 into the size-1 queue; frame (half + 2)
    # emits frame 2 and blocks on the full queue.
    block_frame = RIM_SMOOTH_FRAMES // 2 + 2
    blocked = threading.Event()
    calls = 0

    def on_trace():
        nonlocal calls
        calls += 1

        if calls == block_frame:
            blocked.set()

    _patch_rim_frames(monkeypatch, on_trace=on_trace)

    results = queue.Queue(maxsize=1)
    cancel = threading.Event()
    discarded = threading.Event()
    total_steps = block_frame + 2
    steps = [
        (f"f{index}.png", float(index), {}, set())
        for index in range(1, total_steps + 1)
    ]
    starts = {"a": ("ellipse", [50.0, 50.0, 25.0, 25.0, 0.0])}
    runner = rim_jobs.RimJobRunner()
    worker = threading.Thread(
        target=runner._run_track,
        args=(steps, starts, 10, 200, (), 5, 3, None, cancel, results, discarded),
        daemon=True,
    )
    worker.start()

    assert blocked.wait(timeout=5)

    # Normal stop on a full queue must deliver the blocked frame AND every
    # buffered smoother frame, with TRACK_FINISHED matching emitted frames.
    cancel.set()

    messages = []

    while True:
        kind, payload = results.get(timeout=5)
        messages.append((kind, payload))

        if kind == sam_jobs.TRACK_FINISHED:
            break

    worker.join(timeout=5)

    assert not worker.is_alive()

    track_frames = [
        payload for kind, payload in messages if kind == sam_jobs.TRACK_FRAME
    ]
    finish = messages[-1][1]

    assert [frame["capture_time"] for frame in track_frames[:block_frame]] == [
        float(index) for index in range(1, block_frame + 1)
    ]
    assert finish == {"frames_done": len(track_frames), "total": total_steps}


def test_rim_track_unblocks_on_explicit_discard_when_queue_full(monkeypatch):
    block_frame = RIM_SMOOTH_FRAMES // 2 + 2
    blocked = threading.Event()
    calls = 0

    def on_trace():
        nonlocal calls
        calls += 1

        if calls == block_frame:
            blocked.set()

    _patch_rim_frames(monkeypatch, on_trace=on_trace)

    results = queue.Queue(maxsize=1)
    cancel = threading.Event()
    discarded = threading.Event()
    steps = [
        (f"f{index}.png", float(index), {}, set())
        for index in range(1, block_frame + 3)
    ]
    starts = {"a": ("ellipse", [50.0, 50.0, 25.0, 25.0, 0.0])}
    runner = rim_jobs.RimJobRunner()
    worker = threading.Thread(
        target=runner._run_track,
        args=(steps, starts, 10, 200, (), 5, 3, None, cancel, results, discarded),
        daemon=True,
    )
    worker.start()

    assert blocked.wait(timeout=5)

    cancel.set()
    discarded.set()
    worker.join(timeout=5)

    assert not worker.is_alive()


def test_cancel_all_detaches_active_refiner_and_clears_idle_refiner():
    class _StubRefiner(SamRefiner):
        def traits_init(self):
            self.clear_calls = 0
            self.started = threading.Event()
            self.release = threading.Event()

        def clear_cache(self):
            self.clear_calls += 1

        def prepare(self, image_id, gray_u8):
            self.started.set()
            self.release.wait(timeout=5)

        def segment_point(self, image_id, x_full, y_full):
            return None

    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    # Idle: clear_cache() runs and the refiner stays attached.
    idle_refiner = _StubRefiner()
    controller.refiner = idle_refiner
    controller._cancel_all(discard=True, clear_cache=True)

    assert idle_refiner.clear_calls == 1
    assert controller.refiner is idle_refiner

    # In flight: detach controller.refiner without clearing the active worker's cache.
    active_refiner = _StubRefiner()
    controller.refiner = active_refiner
    controller.runner.pick(
        active_refiner, "f1.png", np.zeros((8, 8), dtype=np.uint8), 4.0, 4.0
    )

    assert active_refiner.started.wait(timeout=5)

    worker = controller.runner._thread
    controller._cancel_all(discard=True, clear_cache=True)

    assert active_refiner.clear_calls == 0
    assert controller.refiner is None

    active_refiner.release.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert active_refiner.clear_calls == 0
