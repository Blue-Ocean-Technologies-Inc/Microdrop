# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Regression tests for SAM drift-tracking clipped-seed detection (#1301)."""

# Standard library imports.
import queue
import threading
from types import SimpleNamespace

# Third-party imports.
import numpy as np

# Microdrop package imports.
from image_viewer.analysis import sam_jobs
from image_viewer.analysis.ai_controller import AiRoiController
from image_viewer.analysis.perspective import perspective_matrix
from image_viewer.analysis.roi_model import RoiAnalysisModel
from image_viewer.model import ImageViewerModel


class _RecordingRefiner:
    """Minimal SamRefiner stand-in that records prepare and segment calls."""

    def __init__(self, size_by_call=None):
        self.prepared = []
        self.segmented = []
        self._size_by_call = size_by_call or {}

    def prepare(self, image_id, gray_u8):
        self.prepared.append(image_id)

    def segment_point(self, image_id, x, y):
        self.segmented.append((image_id, x, y))
        size = self._size_by_call.get((image_id, x, y), 20.0)

        return (x + 2.0, y + 1.0, size)


def _patch_sam_frames(monkeypatch, frames_by_path):
    monkeypatch.setattr(
        sam_jobs.cv2,
        "imread",
        lambda path, flags: frames_by_path[path],
    )
    monkeypatch.setattr(
        sam_jobs,
        "candidate_from_detection",
        lambda detection, prompt: SimpleNamespace(
            ellipse=detection[:2], size=detection[2]
        ),
    )


def _drain_runner(runner):
    messages = []

    while True:
        try:
            messages.append(runner.results.get_nowait())
        except queue.Empty:
            break

    return messages


def test_saturation_ceiling_only_matches_known_sensor_max_codes():
    assert sam_jobs._saturation_ceiling(np.full((16, 16), 255, dtype=np.uint8)) == 255
    assert sam_jobs._saturation_ceiling(np.full((16, 16), 200, dtype=np.uint8)) is None

    for code in (1023, 4095, 16383, 65535):
        frame = np.full((16, 16), code, dtype=np.uint16)

        assert sam_jobs._saturation_ceiling(frame) == code

    assert (
        sam_jobs._saturation_ceiling(np.full((16, 16), 3000, dtype=np.uint16)) is None
    )


def test_clipped_seed_guards_real_edges_specular_highlights_and_bounds():
    frame = np.full((128, 128), 800, dtype=np.uint16)
    # Fully clipped 48x48 neighborhood around (32, 32).
    frame[8:56, 8:56] = 4095
    # Small 10x10 specular highlight at (96, 32) surrounded by normal pixels.
    frame[27:37, 91:101] = 4095
    # Sharp real edge crossing the center at (32, 96): half clipped, half dark.
    frame[72:120, 8:33] = 4095

    ceiling = sam_jobs._saturation_ceiling(frame)

    assert ceiling == 4095
    assert sam_jobs._is_clipped_seed(frame, (32.0, 32.0), ceiling) is True
    assert sam_jobs._is_clipped_seed(frame, (96.0, 32.0), ceiling) is False
    assert sam_jobs._is_clipped_seed(frame, (32.0, 96.0), ceiling) is False
    assert sam_jobs._is_clipped_seed(frame, (500.0, 500.0), ceiling) is False
    assert sam_jobs._is_clipped_seed(frame, (float("nan"), 32.0), ceiling) is False


def test_fully_clipped_frame_skips_prepare_keeps_prior_geometry_and_retries(
    monkeypatch,
):
    normal = np.full((128, 128), 1200, dtype=np.uint16)
    clipped = np.full((128, 128), 4095, dtype=np.uint16)
    _patch_sam_frames(
        monkeypatch,
        {"f1.png": normal, "f2.png": clipped, "f3.png": normal},
    )

    refiner = _RecordingRefiner()
    runner = sam_jobs.SamJobRunner()
    steps = [
        ("f1.png", 1.0, {}, set()),
        ("f2.png", 2.0, {}, set()),
        ("f3.png", 3.0, {}, set()),
    ]
    runner.track(refiner, steps, {"a": (40.0, 40.0), "b": (80.0, 80.0)}, 5, 100)
    runner._thread.join(timeout=5)

    messages = _drain_runner(runner)
    frames = [payload for kind, payload in messages if kind == sam_jobs.TRACK_FRAME]
    finish = [payload for kind, payload in messages if kind == sam_jobs.TRACK_FINISHED]

    # Clipped frame f2 skips expensive refiner.prepare() and segment_point().
    assert refiner.prepared == ["f1.png", "f3.png"]
    assert all(image_id != "f2.png" for image_id, _x, _y in refiner.segmented)

    # f2 reports both ROIs as clipped (not size-rejected) with None candidates.
    assert frames[1]["clipped"] == ["a", "b"]
    assert frames[1]["rejected"] == {}
    assert frames[1]["candidates"] == {"a": None, "b": None}

    # f3 retries from the prior good centers found on f1: (42, 41) and (82, 81).
    f3_prompts = {
        (x, y) for image_id, x, y in refiner.segmented if image_id == "f3.png"
    }

    assert f3_prompts == {(42.0, 41.0), (82.0, 81.0)}
    assert finish == [{"frames_done": 3, "total": 3}]


def test_partial_clipping_skips_only_affected_seeds_and_respects_held_rois(
    monkeypatch,
):
    frame = np.full((160, 160), 900, dtype=np.uint16)
    # Clip ROI a at (32, 32) and held ROI c at (128, 32); leave ROI b at (32, 128) dark.
    frame[8:56, 8:56] = 4095
    frame[8:56, 104:152] = 4095
    _patch_sam_frames(monkeypatch, {"f1.png": frame})

    refiner = _RecordingRefiner()
    runner = sam_jobs.SamJobRunner()
    steps = [("f1.png", 1.0, {}, {"c"})]
    starts = {"a": (32.0, 32.0), "b": (32.0, 128.0), "c": (128.0, 32.0)}
    runner.track(refiner, steps, starts, 5, 100)
    runner._thread.join(timeout=5)

    messages = _drain_runner(runner)
    frames = [payload for kind, payload in messages if kind == sam_jobs.TRACK_FRAME]

    assert refiner.prepared == ["f1.png"]
    assert refiner.segmented == [("f1.png", 32.0, 128.0)]
    assert frames[0]["clipped"] == ["a"]
    assert frames[0]["rejected"] == {}
    assert frames[0]["candidates"]["a"] is None
    assert frames[0]["candidates"]["b"] is not None
    assert "c" not in frames[0]["candidates"]


def test_clipped_detection_uses_perspective_warped_coordinates(monkeypatch):
    # Raw frame is saturated on the left half and dark on the right half.
    # Perspective flip swaps left and right so a seed on the right lands in
    # the warped saturated zone.
    raw = np.full((128, 128), 600, dtype=np.uint16)
    raw[:, :64] = 4095
    _patch_sam_frames(monkeypatch, {"f1.png": raw})

    matrix = perspective_matrix(
        [(0.0, 0.0), (127.0, 0.0), (127.0, 127.0), (0.0, 127.0)],
        [(127.0, 0.0), (0.0, 0.0), (0.0, 127.0), (127.0, 127.0)],
    )
    refiner = _RecordingRefiner()
    runner = sam_jobs.SamJobRunner()
    steps = [("f1.png", 1.0, {}, set())]
    runner.track(refiner, steps, {"a": (96.0, 64.0)}, 5, 100, perspective=matrix)
    runner._thread.join(timeout=5)

    messages = _drain_runner(runner)
    frames = [payload for kind, payload in messages if kind == sam_jobs.TRACK_FRAME]

    assert refiner.prepared == []
    assert refiner.segmented == []
    assert frames[0]["clipped"] == ["a"]


def test_controller_reports_clipped_count_separate_from_size_rejects():
    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)
    controller._start_track_progress("Drift check starting…")

    controller._handle_result(
        sam_jobs.TRACK_FRAME,
        {
            "capture_time": 1.0,
            "candidates": {"a": None, "b": None},
            "rejected": {"a": 600.0},
            "clipped": ["b", "c"],
            "done": 1,
            "total": 2,
        },
    )

    assert analysis.progress_text == (
        "Drift check 1/2 frames, 1 rejected by size, 2 skipped (clipped)"
    )

    controller._handle_result(
        sam_jobs.TRACK_FINISHED,
        {"frames_done": 2, "total": 2},
    )

    assert analysis.progress_text == (
        "Drift tracking done (2 frames checked), "
        "1 detections rejected by size, 2 clipped seeds skipped"
    )

    # Rim trace payloads omit "clipped" and reset counters on the next run.
    controller._start_track_progress("Rim trace starting…")
    controller._handle_result(
        sam_jobs.TRACK_FRAME,
        {
            "capture_time": 1.0,
            "candidates": {},
            "rejected": {},
            "done": 1,
            "total": 1,
        },
        from_rim_tracer=True,
    )

    assert analysis.progress_text == "Rim trace 1/1 frames"


def test_saturated_cluster_gate_avoids_serializing_frames_with_scattered_highlights(
    monkeypatch,
):
    # Frame with isolated hot pixels and several scattered 8x8 specular glints
    # at the sensor ceiling (4095), but no >=24x24 saturated cluster.
    highlights = np.full((160, 160), 800, dtype=np.uint16)
    highlights[10, 10] = 4095
    highlights[20:28, 30:38] = 4095
    highlights[90:98, 110:118] = 4095
    highlights[130:138, 40:48] = 4095

    assert sam_jobs._saturation_ceiling(highlights) == 4095
    assert sam_jobs._has_saturated_cluster(highlights, 4095) is False

    # A real 48x48 saturated patch passes the necessary-condition gate.
    clustered = highlights.copy()
    clustered[40:88, 40:88] = 4095

    assert sam_jobs._has_saturated_cluster(clustered, 4095) is True

    # Verify the prefetcher prepares f2 while f1 is still decoding (no wait
    # on tracked centers for ordinary frames with scattered highlights).
    f2_prepared = threading.Event()
    _patch_sam_frames(monkeypatch, {"f1.png": highlights, "f2.png": highlights})

    class _PipelineRefiner(_RecordingRefiner):
        def prepare(self, image_id, gray_u8):
            super().prepare(image_id, gray_u8)

            if image_id == "f2.png":
                f2_prepared.set()

        def segment_point(self, image_id, x, y):
            if image_id == "f1.png":
                assert f2_prepared.wait(timeout=5)

            return super().segment_point(image_id, x, y)

    refiner = _PipelineRefiner()
    runner = sam_jobs.SamJobRunner()
    steps = [("f1.png", 1.0, {}, set()), ("f2.png", 2.0, {}, set())]
    runner.track(refiner, steps, {"a": (80.0, 80.0)}, 5, 100)
    runner._thread.join(timeout=5)

    assert f2_prepared.is_set()
    assert refiner.prepared == ["f1.png", "f2.png"]


def test_large_droplet_with_clipped_center_and_visible_rim_is_not_skipped(monkeypatch):
    # Large droplet (radius 60 px) whose bright 64x64 core is saturated (> 48x48)
    # while its outer rim at radius 60 px stays clearly visible.
    partial_core = np.full((256, 256), 800, dtype=np.uint16)
    partial_core[96:160, 96:160] = 4095

    # Same droplet completely buried in saturation (footprint + border).
    fully_buried = np.full((256, 256), 4095, dtype=np.uint16)

    large_shape = ("ellipse", [128.0, 128.0, 60.0, 60.0, 0.0])
    small_shape = ("ellipse", [64.0, 64.0, 10.0, 10.0, 0.0])

    # Small ROI enforces the 48-px minimum (half-extent 24); large ROI expands
    # to cover its footprint plus border.
    assert sam_jobs._clip_half_extents(*small_shape) == (24, 24)
    large_extents = sam_jobs._clip_half_extents(*large_shape)
    assert large_extents == (68, 68)
    assert (
        sam_jobs._is_clipped_seed(
            partial_core, (128.0, 128.0), 4095, half_extents=large_extents
        )
        is False
    )
    assert (
        sam_jobs._is_clipped_seed(
            fully_buried, (128.0, 128.0), 4095, half_extents=large_extents
        )
        is True
    )

    _patch_sam_frames(
        monkeypatch,
        {"f1.png": partial_core, "f2.png": fully_buried},
    )
    refiner = _RecordingRefiner(size_by_call={("f1.png", 128.0, 128.0): 120.0})
    runner = sam_jobs.SamJobRunner()
    steps = [("f1.png", 1.0, {}, set()), ("f2.png", 2.0, {}, set())]
    runner.track(
        refiner,
        steps,
        {"big": (128.0, 128.0)},
        5,
        200,
        start_shapes={"big": large_shape},
    )
    runner._thread.join(timeout=5)

    messages = _drain_runner(runner)
    frames = [payload for kind, payload in messages if kind == sam_jobs.TRACK_FRAME]

    # f1 segments the large droplet despite its 64x64 clipped core; f2 skips
    # both prepare() and segment_point() because the whole footprint is clipped.
    assert refiner.prepared == ["f1.png"]
    assert refiner.segmented == [("f1.png", 128.0, 128.0)]
    assert frames[0]["clipped"] == []
    assert frames[0]["candidates"]["big"] is not None
    assert frames[1]["clipped"] == ["big"]
    assert frames[1]["candidates"] == {"big": None}
