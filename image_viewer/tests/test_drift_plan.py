# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The drift tracker's plan: segmented frames, restarts from the user's
corrections, and the ROIs held off a frame."""

# Standard library imports.
import queue
import threading
from pathlib import Path
from types import SimpleNamespace

# Third-party imports.
import numpy as np

# Microdrop package imports.
from image_viewer.analysis import ai_controller, sam_jobs
from image_viewer.analysis.ai_controller import AiRoiController, drift_start_text
from image_viewer.analysis.drift_plan import drift_steps, frame_plan, rim_steps
from image_viewer.analysis.roi_model import AnalysisSession, Roi, RoiAnalysisModel
from image_viewer.model import ImageViewerModel

FRAMES = [(f"f{index}.png", float(index)) for index in range(1, 8)]


def _roi(**traits):
    return Roi(kind="ellipse", geometry=[10.0, 10.0, 3.0, 3.0, 0.0], **traits)


def test_every_interval_th_frame_and_the_last_are_segmented():
    steps = drift_steps(FRAMES, [_roi()], 3)

    assert [capture_time for _path, capture_time, _seeds, _held in steps] == [
        1.0,
        4.0,
        7.0,
    ]
    assert all(seeds == {} and held == set() for *_rest, seeds, held in steps)


def test_a_correction_restarts_the_chain_and_holds_its_own_frame():
    roi = _roi(local_overrides={4.0: [40.0, 41.0, 3.0, 3.0, 0.0]})

    seeds, held = frame_plan([roi], 4.0)

    assert seeds == {roi.roi_id: (40.0, 41.0)}
    assert held == {roi.roi_id}

    steps = drift_steps(FRAMES, [roi], 3)

    assert steps[1][2:] == ({roi.roi_id: (40.0, 41.0)}, {roi.roi_id})
    assert steps[2][2:] == ({}, set())


def test_a_correction_between_segmented_frames_seeds_the_next_one():
    roi = _roi(
        local_overrides={
            2.0: [20.0, 20.0, 3.0, 3.0, 0.0],
            3.0: [30.0, 31.0, 3.0, 3.0, 0.0],
        }
    )

    steps = drift_steps(FRAMES, [roi], 3)

    # Segmented from the later correction, not held: frame 4 is the
    # tracker's to write.
    assert steps[1][1] == 4.0
    assert steps[1][2:] == ({roi.roi_id: (30.0, 31.0)}, set())


def test_an_roi_deleted_from_a_frame_is_held_off_it():
    deleted_here = _roi(absent_at=[4.0])
    deleted_onward = _roi(absent_from=7.0)
    kept = _roi()

    steps = drift_steps(FRAMES, [deleted_here, deleted_onward, kept], 3)

    assert steps[0][3] == set()
    assert steps[1][3] == {deleted_here.roi_id}
    assert steps[2][3] == {deleted_onward.roi_id}


class _FakeRefiner:
    """Records each segment_point prompt; "finds" the droplet one pixel
    right of wherever it is prompted, ``sizes[frame]`` px across (10 px
    by default)."""

    def __init__(self, sizes=None):
        self.prompts = []
        self.sizes = sizes or {}

    def prepare(self, image_id, image):
        pass

    def segment_point(self, image_id, cx, cy):
        self.prompts.append((image_id, cx, cy))

        return (cx + 1.0, cy, self.sizes.get(image_id, 10.0))


def _fake_frames_and_candidates(monkeypatch):
    monkeypatch.setattr(
        sam_jobs.cv2, "imread", lambda path, flags: np.zeros((4, 4), np.uint16)
    )
    monkeypatch.setattr(sam_jobs, "embedding_id", lambda path, perspective: path)
    monkeypatch.setattr(
        sam_jobs,
        "candidate_from_detection",
        lambda detection, prompt: SimpleNamespace(
            ellipse=detection[:2], size=detection[2]
        ),
    )


def _track_frames(results):
    frames = []

    while not results.empty():
        kind, payload = results.get()

        if kind == sam_jobs.TRACK_FRAME:
            frames.append(payload)

    return frames


def test_the_runner_restarts_from_seeds_and_leaves_held_rois_alone(monkeypatch):
    _fake_frames_and_candidates(monkeypatch)
    refiner = _FakeRefiner()
    results = queue.Queue()
    steps = [
        ("f1.png", 1.0, {}, set()),
        ("f2.png", 2.0, {"a": (50.0, 50.0)}, {"a"}),
        ("f3.png", 3.0, {}, {"b"}),
    ]
    starts = {"a": (10.0, 10.0), "b": (20.0, 20.0)}

    sam_jobs.SamJobRunner()._run_track(
        refiner, steps, starts, 0, 100, (), threading.Event(), results
    )

    assert sorted(refiner.prompts) == [
        ("f1.png", 10.0, 10.0),
        ("f1.png", 20.0, 20.0),
        ("f2.png", 21.0, 20.0),  # a is held on f2: only b is segmented
        ("f3.png", 50.0, 50.0),  # a restarts from its correction
    ]

    frames = [
        (payload["capture_time"], sorted(payload["candidates"]))
        for payload in _track_frames(results)
    ]

    assert frames == [(1.0, ["a", "b"]), (2.0, ["b"]), (3.0, ["a"])]


def test_an_out_of_window_detection_is_rejected_and_not_chained(monkeypatch):
    _fake_frames_and_candidates(monkeypatch)
    refiner = _FakeRefiner(sizes={"f2.png": 500.0})
    results = queue.Queue()
    steps = [
        ("f1.png", 1.0, {}, set()),
        ("f2.png", 2.0, {}, set()),
        ("f3.png", 3.0, {}, set()),
    ]

    sam_jobs.SamJobRunner()._run_track(
        refiner, steps, {"a": (10.0, 10.0)}, 5, 100, (), threading.Event(), results
    )

    # f2's background grab is found at 12 but rejected: f3 is segmented
    # from f1's accepted centre, 11.
    assert refiner.prompts == [
        ("f1.png", 10.0, 10.0),
        ("f2.png", 11.0, 10.0),
        ("f3.png", 11.0, 10.0),
    ]

    frames = _track_frames(results)

    assert frames[1]["candidates"] == {"a": None}
    assert frames[1]["rejected"] == {"a": 500.0}
    assert frames[0]["rejected"] == frames[2]["rejected"] == {}
    assert frames[2]["candidates"]["a"].ellipse == (12.0, 10.0)


def test_rim_steps_cover_every_frame_and_seed_from_the_corrected_shape():
    shape = [40.0, 41.0, 3.0, 3.0, 0.0]
    roi = _roi(local_overrides={4.0: shape})

    steps = rim_steps(FRAMES, [roi])

    assert [capture_time for _path, capture_time, *_rest in steps] == [
        capture_time for _path, capture_time in FRAMES
    ]
    assert steps[3][2:] == ({roi.roi_id: ("ellipse", shape)}, {roi.roi_id})
    assert all(
        seeds == {} for index, (*_rest, seeds, _held) in enumerate(steps) if index != 3
    )


def test_drift_start_text_uses_checked_total_and_ordinals():
    assert (
        drift_start_text(23, 67, 3)
        == "Drift check starting (23 of 67 frames, every 3rd)…"
    )
    assert drift_start_text(67, 67, 1) == "Drift check starting (67 frames)…"
    assert drift_start_text(1, 1, 1) == "Drift check starting (1 frame)…"
    assert drift_start_text(1, 1, 3) == "Drift check starting (1 frame)…"
    assert drift_start_text(2, 2, 3) == "Drift check starting (2 frames)…"

    for interval, expected in [
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (23, "23rd"),
        (111, "111th"),
        (112, "112th"),
        (113, "113th"),
        (121, "121st"),
    ]:
        assert (
            drift_start_text(2, 200, interval)
            == f"Drift check starting (2 of 200 frames, every {expected})…"
        )


def test_drift_start_message_matches_progress_total_with_exclusions_and_last_frame(
    monkeypatch,
):
    _fake_frames_and_candidates(monkeypatch)
    monkeypatch.setattr(ai_controller, "sam_available", lambda: True)
    monkeypatch.setattr(ai_controller, "model_is_cached", lambda name: True)
    monkeypatch.setattr(
        ai_controller,
        "capture_timestamp",
        lambda path: float(int(Path(path).stem[1:])),
    )

    # 10 images after f0.png, minus 2 excluded = 8 later frames.
    # Interval 3 checks indices 0, 3, 6 plus the last (7) -> 4 frames.
    paths = [Path(f"f{index}.png") for index in range(11)]
    viewer = ImageViewerModel(paths=paths, current_path=str(paths[0]))
    analysis = RoiAnalysisModel(
        session=AnalysisSession(
            rois=[_roi()],
            excluded_images=["f2.png", "f5.png"],
        ),
    )
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)
    analysis.ai_drift_interval = 3
    monkeypatch.setattr(
        controller, "_refiner_for_current_model", lambda settings=None: _FakeRefiner()
    )

    captured_steps = []
    real_track = controller.runner.track

    def spy_track(refiner, steps, *args, **kwargs):
        captured_steps.extend(steps)

        return real_track(refiner, steps, *args, **kwargs)

    monkeypatch.setattr(controller.runner, "track", spy_track)

    analysis.ai_track_button = True

    assert len(captured_steps) == 4
    assert analysis.progress_text == "Drift check starting (4 of 8 frames, every 3rd)…"

    controller.runner._thread.join(timeout=5)
    controller._handle_result(*controller.runner.results.get_nowait())

    assert analysis.progress_text == "Drift check 1/4 frames"
    assert analysis.ai_track_total == len(captured_steps)

    controller.drain_results()
