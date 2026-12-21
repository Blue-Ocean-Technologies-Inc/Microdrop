# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Regression tests for Image Viewer analysis preferences: defaults,
wiring of Group 1 session defaults, per-experiment precedence, worker
settings snapshotting for Groups 2 and 3, and odd-only rim smoothing."""

# Third-party imports.
import numpy as np
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences
from traits.api import TraitError

# Microdrop package imports.
from image_viewer.analysis import ai_controller, rim_jobs, sam_jobs
from image_viewer.analysis.ai_controller import AiRoiController
from image_viewer.analysis.consts import (
    AI_CACHE_SIZE,
    AI_DECODE_MAX_WORKERS,
    AI_DETECT_GRID_TARGET_POINTS,
    AI_DETECT_MAX_MASK_AREA_FRACTION,
    AI_DETECT_MIN_MASK_AREA_PX,
    AI_DRIFT_CHECK_INTERVAL_DEFAULT,
    AI_ENCODE_WORK_WIDTH_PX,
    AI_MAX_SIZE_DEFAULT_PX,
    AI_MIN_SIZE_DEFAULT_PX,
    AI_NORMALIZE_HIGH_PERCENTILE,
    AI_NORMALIZE_LOW_PERCENTILE,
    AI_SIGNIFICANCE_DEFAULT,
    CLIP_NEIGHBORHOOD_HALF_PX,
    CLIP_SATURATED_FRACTION,
    RIM_GAP_SEARCH_PX,
    RIM_GAP_SECONDS,
    RIM_RAYS,
    RIM_SEARCH_PX_DEFAULT,
    RIM_SMOOTH_FRAMES,
    RIM_WIDTH_PX_DEFAULT,
    RING_GAP_PX,
    RING_THICKNESS_PX,
    ROI_BATCH_PROTOCOL_WORKERS,
    ROLLING_BALL_RADIUS_PX,
)
from image_viewer.analysis.rim_tracer import RimTemporalMedian
from image_viewer.analysis.roi_batch import RoiBatchRunner
from image_viewer.analysis.roi_controller import RoiAnalysisController
from image_viewer.analysis.roi_model import (
    AnalysisSession,
    BackgroundRing,
    Roi,
    RoiAnalysisModel,
    RollingBall,
)
from image_viewer.analysis.roi_store import save_session
from image_viewer.analysis.sam_detect import SamRefiner
from image_viewer.model import ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences, ImageViewerPreferencesPane


def _in_memory_preferences(**overrides):
    """Build an isolated ImageViewerPreferences backed by an in-memory node."""
    return ImageViewerPreferences(preferences=Preferences(), **overrides)


def test_preference_defaults_equal_analysis_constants():
    prefs = _in_memory_preferences()

    # Group 1: Analysis Defaults.
    assert prefs.ai_significance == AI_SIGNIFICANCE_DEFAULT
    assert prefs.ai_min_size == AI_MIN_SIZE_DEFAULT_PX
    assert prefs.ai_max_size == AI_MAX_SIZE_DEFAULT_PX
    assert prefs.ai_drift_interval == AI_DRIFT_CHECK_INTERVAL_DEFAULT
    assert prefs.rim_width_px == RIM_WIDTH_PX_DEFAULT
    assert prefs.rim_search_px == RIM_SEARCH_PX_DEFAULT
    assert prefs.ring_gap_px == RING_GAP_PX
    assert prefs.ring_thickness_px == RING_THICKNESS_PX
    assert prefs.rolling_ball_radius_px == ROLLING_BALL_RADIUS_PX

    # Group 2: Detection Quality.
    assert prefs.ai_normalize_low_percentile == AI_NORMALIZE_LOW_PERCENTILE
    assert prefs.ai_normalize_high_percentile == AI_NORMALIZE_HIGH_PERCENTILE
    assert prefs.ai_detect_grid_target_points == AI_DETECT_GRID_TARGET_POINTS
    assert prefs.ai_detect_min_mask_area_px == AI_DETECT_MIN_MASK_AREA_PX
    assert prefs.ai_detect_max_mask_area_fraction == AI_DETECT_MAX_MASK_AREA_FRACTION
    assert prefs.rim_gap_seconds == RIM_GAP_SECONDS
    assert prefs.rim_gap_search_px == RIM_GAP_SEARCH_PX
    assert prefs.rim_smooth_frames == RIM_SMOOTH_FRAMES
    assert prefs.clip_saturated_fraction == CLIP_SATURATED_FRACTION
    assert prefs.clip_neighborhood_half_px == CLIP_NEIGHBORHOOD_HALF_PX

    # Group 3: Performance (Advanced).
    assert prefs.ai_encode_work_width_px == AI_ENCODE_WORK_WIDTH_PX
    assert prefs.ai_cache_size == AI_CACHE_SIZE
    assert prefs.ai_decode_max_workers == AI_DECODE_MAX_WORKERS
    assert prefs.roi_batch_protocol_workers == ROI_BATCH_PROTOCOL_WORKERS


def test_wired_analysis_model_starts_with_group1_preference_defaults():
    prefs = _in_memory_preferences(
        ai_significance=7,
        ai_min_size=40,
        ai_max_size=1200,
        ai_drift_interval=9,
        rim_width_px=11,
        rim_search_px=14,
        ring_gap_px=8,
        ring_thickness_px=12,
        rolling_ball_radius_px=95,
    )
    viewer = ImageViewerModel(preferences=prefs)
    analysis = RoiAnalysisModel()
    _roi_ctrl = RoiAnalysisController(viewer_model=viewer, analysis_model=analysis)
    _ai_ctrl = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    assert analysis.ai_significance == 7
    assert analysis.ai_min_size == 40
    assert analysis.ai_max_size == 1200
    assert analysis.ai_drift_interval == 9
    assert analysis.rim_width_px == 11
    assert analysis.rim_search_px == 14
    assert analysis.session.ring.gap_px == 8
    assert analysis.session.ring.thickness_px == 12
    assert analysis.session.ball.radius_px == 95

    # Editing the panel must not write back to preferences.
    analysis.ai_significance = 3
    analysis.rim_width_px = 6
    analysis.session.ring.gap_px = 15
    analysis.session.ball.radius_px = 120

    assert prefs.ai_significance == 7
    assert prefs.rim_width_px == 11
    assert prefs.ring_gap_px == 8
    assert prefs.rolling_ball_radius_px == 95


def test_new_session_reapplies_group1_preference_defaults():
    prefs = _in_memory_preferences(ai_significance=7, rim_width_px=11)
    viewer = ImageViewerModel(preferences=prefs)
    analysis = RoiAnalysisModel()
    _ai_ctrl = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    prefs.ai_significance = 4
    prefs.rim_width_px = 13
    analysis.ai_significance = 2
    analysis.rim_width_px = 6
    analysis.session = AnalysisSession()

    assert analysis.ai_significance == 4
    assert analysis.rim_width_px == 13


def test_saved_per_experiment_ring_and_ball_win_over_preferences(tmp_path):
    exp_saved = tmp_path / "exp_saved"
    exp_fresh = tmp_path / "exp_fresh"
    exp_saved.mkdir()
    exp_fresh.mkdir()

    # Saved values match the factory constants, yet must still beat the
    # customised preferences once persisted in roi_config.json.
    save_session(
        exp_saved,
        AnalysisSession(
            ring=BackgroundRing(gap_px=RING_GAP_PX, thickness_px=RING_THICKNESS_PX),
            ball=RollingBall(radius_px=ROLLING_BALL_RADIUS_PX),
        ),
    )

    prefs = _in_memory_preferences(
        ring_gap_px=9,
        ring_thickness_px=13,
        rolling_ball_radius_px=110,
    )
    viewer = ImageViewerModel(preferences=prefs)
    analysis = RoiAnalysisModel()
    _roi_ctrl = RoiAnalysisController(viewer_model=viewer, analysis_model=analysis)

    viewer.browsed_directory = str(exp_saved)

    assert analysis.session.ring.gap_px == RING_GAP_PX
    assert analysis.session.ring.thickness_px == RING_THICKNESS_PX
    assert analysis.session.ball.radius_px == ROLLING_BALL_RADIUS_PX

    viewer.browsed_directory = str(exp_fresh)

    assert analysis.session.ring.gap_px == 9
    assert analysis.session.ring.thickness_px == 13
    assert analysis.session.ball.radius_px == 110


def test_detect_all_job_receives_group2_and_group3_preferences(monkeypatch):
    captured = {}

    class _StubRefiner(SamRefiner):
        def traits_init(self):
            pass

        def prepare(self, image_id, gray_u8):
            captured["prepared"] = image_id

        def segment_grid(
            self,
            image_id,
            image_shape,
            target_points=AI_DETECT_GRID_TARGET_POINTS,
            progress_cb=None,
            cancel=None,
            min_mask_area_px=AI_DETECT_MIN_MASK_AREA_PX,
            max_mask_area_fraction=AI_DETECT_MAX_MASK_AREA_FRACTION,
            max_workers=AI_DECODE_MAX_WORKERS,
        ):
            captured["segment_grid"] = {
                "target_points": target_points,
                "min_mask_area_px": min_mask_area_px,
                "max_mask_area_fraction": max_mask_area_fraction,
                "max_workers": max_workers,
            }

            return []

    def fake_normalize(array, low_pct=0.0, high_pct=100.0):
        captured["normalize"] = (low_pct, high_pct)

        return np.zeros(array.shape, dtype=np.uint8)

    monkeypatch.setattr(ai_controller, "sam_available", lambda: True)
    monkeypatch.setattr(ai_controller, "model_is_cached", lambda name: True)
    monkeypatch.setattr(ai_controller, "SamRefiner", _StubRefiner)
    monkeypatch.setattr(sam_jobs, "normalize_to_uint8", fake_normalize)

    prefs = _in_memory_preferences(
        ai_normalize_low_percentile=3.5,
        ai_normalize_high_percentile=95.0,
        ai_detect_grid_target_points=64,
        ai_detect_min_mask_area_px=120,
        ai_detect_max_mask_area_fraction=0.55,
        ai_encode_work_width_px=1024,
        ai_cache_size=6,
        ai_decode_max_workers=3,
    )
    viewer = ImageViewerModel(preferences=prefs)
    viewer.current_path = "frame_2026_07_20-10_00_00_raw.png"
    viewer.array = np.full((32, 32), 1000, dtype=np.uint16)
    analysis = RoiAnalysisModel()
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    analysis.ai_detect_button = True
    controller.runner._thread.join(timeout=5)

    assert controller.refiner.work_width == 1024
    assert controller.refiner.work_cache_size == 6
    assert controller.refiner._session.cache_size == 6
    assert captured["normalize"] == (3.5, 95.0)
    assert captured["segment_grid"] == {
        "target_points": 64,
        "min_mask_area_px": 120,
        "max_mask_area_fraction": 0.55,
        "max_workers": 3,
    }


def test_track_job_receives_clipping_and_normalize_preferences(monkeypatch):
    # 24x24 saturated block (~88% of a 24x24 window around (40, 40)):
    # skipped when clip_neighborhood_half_px=12 and clip_saturated_fraction=0.82,
    # would NOT be skipped under the defaults (half=24, fraction=0.98).
    frame = np.full((128, 128), 800, dtype=np.uint16)
    frame[28:52, 28:52] = 4095
    frame[28:31, 28:52] = 800  # 21/24 = 87.5% saturated inside [28:52, 28:52]

    class _StubRefiner(SamRefiner):
        def traits_init(self):
            self.prepared = []

        def prepare(self, image_id, gray_u8):
            self.prepared.append(image_id)

        def segment_point(self, image_id, x_full, y_full):
            return None

    monkeypatch.setattr(ai_controller, "sam_available", lambda: True)
    monkeypatch.setattr(ai_controller, "model_is_cached", lambda name: True)
    monkeypatch.setattr(ai_controller, "SamRefiner", _StubRefiner)
    monkeypatch.setattr(sam_jobs.cv2, "imread", lambda path, flags: frame)

    prefs = _in_memory_preferences(
        clip_saturated_fraction=0.82,
        clip_neighborhood_half_px=12,
    )
    f0 = "a_2026_07_20-10_00_00_raw.png"
    f1 = "a_2026_07_20-10_00_01_raw.png"
    viewer = ImageViewerModel(preferences=prefs, paths=[f0, f1], current_path=f0)
    roi = Roi(
        roi_id="roi_1",
        name="ROI 1",
        kind="ellipse",
        geometry=[40.0, 40.0, 4.0, 4.0, 0.0],
        base_anchor=0.0,
    )
    analysis = RoiAnalysisModel(session=AnalysisSession(rois=[roi]))
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    analysis.ai_track_button = True
    controller.runner._thread.join(timeout=5)
    controller.drain_results()

    assert controller.refiner.prepared == []
    assert controller._track_clipped == 1


def test_last_run_settings_is_none_on_fresh_controller():
    viewer = ImageViewerModel(preferences=_in_memory_preferences())
    controller = AiRoiController(viewer_model=viewer, analysis_model=RoiAnalysisModel())

    assert controller.last_run_settings is None


def test_track_records_last_run_settings_from_snapshot_given_to_runner(monkeypatch):
    received = []

    class _StubRefiner(SamRefiner):
        def traits_init(self):
            pass

    monkeypatch.setattr(ai_controller, "sam_available", lambda: True)
    monkeypatch.setattr(ai_controller, "model_is_cached", lambda name: True)
    monkeypatch.setattr(ai_controller, "SamRefiner", _StubRefiner)

    prefs = _in_memory_preferences(clip_saturated_fraction=0.82, ai_cache_size=6)
    f0 = "a_2026_07_20-10_00_00_raw.png"
    f1 = "a_2026_07_20-10_00_01_raw.png"
    viewer = ImageViewerModel(preferences=prefs, paths=[f0, f1], current_path=f0)
    roi = Roi(
        roi_id="roi_1",
        name="ROI 1",
        kind="ellipse",
        geometry=[40.0, 40.0, 4.0, 4.0, 0.0],
        base_anchor=0.0,
    )
    analysis = RoiAnalysisModel(session=AnalysisSession(rois=[roi]))
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)
    monkeypatch.setattr(
        controller.runner,
        "track",
        lambda *args, settings=None, **kwargs: received.append(settings),
    )

    analysis.ai_track_button = True
    recorded = controller.last_run_settings

    assert len(received) == 1
    assert recorded["kind"] == "track"
    assert isinstance(recorded["started_at"], float)
    assert recorded["settings"] == received[0]._asdict()
    assert recorded["settings"]["clip_saturated_fraction"] == 0.82

    prefs.clip_saturated_fraction = 0.9
    prefs.ai_cache_size = 9

    assert controller.last_run_settings["settings"] == received[0]._asdict()
    assert controller.last_run_settings["settings"]["ai_cache_size"] == 6


def test_rim_trace_job_receives_rim_preferences(monkeypatch):
    captured = {"trace_calls": [], "windows": []}

    class _RecordingMedian(RimTemporalMedian):
        def __init__(self, **traits):
            super().__init__(**traits)
            captured["windows"].append(self.window)

    def fake_trace(
        image,
        chain,
        search_px,
        rim_width_px,
        after_gap=False,
        gap_search_px=RIM_GAP_SEARCH_PX,
    ):
        captured["trace_calls"].append((after_gap, gap_search_px))

        return (
            np.full(RIM_RAYS, 20.0, dtype=np.float32),
            (50.0, 50.0),
            np.ones(RIM_RAYS, dtype=bool),
        )

    monkeypatch.setattr(
        rim_jobs,
        "_read_frame",
        lambda path, perspective: np.zeros((32, 32), dtype=np.uint8),
    )
    monkeypatch.setattr(rim_jobs, "trace_chain", fake_trace)
    monkeypatch.setattr(rim_jobs, "RimTemporalMedian", _RecordingMedian)

    prefs = _in_memory_preferences(
        rim_gap_seconds=5,
        rim_gap_search_px=75,
        rim_smooth_frames=3,
    )
    # 10 s apart: triggers after_gap under rim_gap_seconds=5 (default is 30).
    f0 = "a_2026_07_20-10_00_00_raw.png"
    f1 = "a_2026_07_20-10_00_10_raw.png"
    viewer = ImageViewerModel(preferences=prefs, paths=[f0, f1], current_path=f0)
    roi = Roi(
        roi_id="roi_1",
        name="ROI 1",
        kind="ellipse",
        geometry=[50.0, 50.0, 20.0, 20.0, 0.0],
        base_anchor=0.0,
    )
    analysis = RoiAnalysisModel(session=AnalysisSession(rois=[roi]))
    controller = AiRoiController(viewer_model=viewer, analysis_model=analysis)

    analysis.trace_rims_button = True
    controller.rim_runner._thread.join(timeout=5)

    assert captured["windows"] == [3]
    # First call is start_frame (after_gap=False); second is f1 (after_gap=True).
    assert captured["trace_calls"] == [(False, 75), (True, 75)]


def test_protocol_run_batch_uses_preference_worker_limit():
    started = []

    class _RecordingRunner(RoiBatchRunner):
        def start(self, work_items, max_in_flight=0):
            started.append(max_in_flight)

        def cancel(self):
            pass

    prefs = _in_memory_preferences(roi_batch_protocol_workers=5)
    viewer = ImageViewerModel(preferences=prefs, paths=["f1.png"])
    roi = Roi(
        roi_id="roi_1",
        name="ROI 1",
        kind="ellipse",
        geometry=[10.0, 10.0, 5.0, 5.0, 0.0],
        base_anchor=0.0,
    )
    analysis = RoiAnalysisModel(
        session=AnalysisSession(rois=[roi]),
        protocol_running=True,
    )
    controller = RoiAnalysisController(
        viewer_model=viewer,
        analysis_model=analysis,
        runner=_RecordingRunner(),
    )

    controller._start_batch([("f1.png", {"roi_1": ("ellipse", (10, 10, 5, 5, 0))}, ())])

    assert started == [5]


def test_preferences_pane_builds_all_analysis_groups():
    pane = ImageViewerPreferencesPane(model=_in_memory_preferences())
    view = pane.trait_view("view")
    items = view.content.content[0].content
    group_labels = [item.label for item in items if getattr(item, "label", "")]

    assert group_labels == [
        "Experiments",
        "AI ROI Detection",
        "Analysis Defaults",
        "Detection Quality",
        "Performance (Advanced)",
    ]


def test_even_rim_smooth_frames_rounds_up_to_next_odd():
    # Direct assignment rounds even values up to the next odd integer.
    prefs = _in_memory_preferences()

    for even_value, expected in ((2, 3), (8, 9), (20, 21)):
        prefs.rim_smooth_frames = even_value

        assert prefs.rim_smooth_frames == expected

    for odd_value in (1, 7, 21):
        prefs.rim_smooth_frames = odd_value

        assert prefs.rim_smooth_frames == odd_value

    # Constructor and loaded preferences node values round the same way.
    assert _in_memory_preferences(rim_smooth_frames=6).rim_smooth_frames == 7

    node = Preferences()
    node.set("microdrop.image_viewer.rim_smooth_frames", "10")
    loaded = ImageViewerPreferences(preferences=node)

    assert loaded.rim_smooth_frames == 11

    with pytest.raises(TraitError):
        prefs.rim_smooth_frames = 0

    with pytest.raises(TraitError):
        prefs.rim_smooth_frames = 22
