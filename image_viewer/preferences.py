# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Image viewer preferences: the display window, the last scale
calibration, saved fit equations, the hidden image file types, the folder
depth searched, and the image analysis / AI ROI detection options."""

# Enthought library imports.
from apptools.preferences.api import PreferencesHelper
from envisage.ui.tasks.api import PreferencesCategory, PreferencesPane
from traits.api import Bool, Float, Int, List, Range, Str, observe
from traitsui.api import EnumEditor, Item, Label, RangeEditor, VGroup, View

# Microdrop style imports.
from microdrop_style.text_styles import preferences_group_style_sheet

# Microdrop utils imports.
from microdrop_utils.preferences_UI_helpers import create_item_label_group
from microdrop_utils.traitsui_qt_helpers import DoubleSpinBoxEditor, SteppedSpinEditor

# Local imports.
from .analysis.consts import (
    AI_CACHE_SIZE,
    AI_CACHE_SIZE_BOUNDS,
    AI_DECODE_MAX_WORKERS,
    AI_DECODE_MAX_WORKERS_BOUNDS,
    AI_DETECT_GRID_POINTS_BOUNDS,
    AI_DETECT_GRID_TARGET_POINTS,
    AI_DETECT_MAX_MASK_AREA_FRACTION,
    AI_DETECT_MAX_MASK_AREA_FRACTION_BOUNDS,
    AI_DETECT_MIN_MASK_AREA_BOUNDS_PX,
    AI_DETECT_MIN_MASK_AREA_PX,
    AI_DRIFT_CHECK_INTERVAL_BOUNDS,
    AI_DRIFT_CHECK_INTERVAL_DEFAULT,
    AI_ENCODE_WORK_WIDTH_BOUNDS_PX,
    AI_ENCODE_WORK_WIDTH_PX,
    AI_MAX_SIZE_DEFAULT_PX,
    AI_MIN_SIZE_DEFAULT_PX,
    AI_NORMALIZE_HIGH_BOUNDS,
    AI_NORMALIZE_HIGH_PERCENTILE,
    AI_NORMALIZE_LOW_BOUNDS,
    AI_NORMALIZE_LOW_PERCENTILE,
    AI_SIGNIFICANCE_BOUNDS,
    AI_SIGNIFICANCE_DEFAULT,
    AI_SIZE_FILTER_CEILING_PX,
    CLIP_NEIGHBORHOOD_HALF_BOUNDS_PX,
    CLIP_NEIGHBORHOOD_HALF_PX,
    CLIP_SATURATED_FRACTION,
    CLIP_SATURATED_FRACTION_BOUNDS,
    RIM_GAP_SEARCH_BOUNDS_PX,
    RIM_GAP_SEARCH_PX,
    RIM_GAP_SECONDS,
    RIM_GAP_SECONDS_BOUNDS,
    RIM_SEARCH_BOUNDS_PX,
    RIM_SEARCH_PX_DEFAULT,
    RIM_SMOOTH_FRAMES,
    RIM_SMOOTH_FRAMES_BOUNDS,
    RIM_WIDTH_BOUNDS_PX,
    RIM_WIDTH_PX_DEFAULT,
    RING_GAP_BOUNDS_PX,
    RING_GAP_PX,
    RING_THICKNESS_BOUNDS_PX,
    RING_THICKNESS_PX,
    ROI_BATCH_PROTOCOL_WORKERS,
    ROI_BATCH_PROTOCOL_WORKERS_BOUNDS,
    ROLLING_BALL_RADIUS_BOUNDS_PX,
    ROLLING_BALL_RADIUS_PX,
)
from .analysis.sam_detect import AI_MODEL_OPTIONS, DEFAULT_AI_MODEL
from .consts import (
    DEVICE_OUTLINE_ALPHA_PCT,
    DEVICE_OUTLINE_COLOR,
    FOLDER_DEPTH_ANY,
    LEGACY_PREFERENCE_KEYS,
    PREFERENCES_PATH,
)
from .scale_bar import DEFAULT_UNIT

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class _OddRange(Range):
    """Integer Range that rounds any even value up to the next odd integer
    within the trait's bounds (so centred temporal-median windows stay odd
    even when loaded from an edited preferences.ini or typed by hand)."""

    def validate(self, obj, name, value):
        validated = super().validate(obj, name, value)

        if validated % 2 == 0:
            validated = validated + 1 if validated < self._high else validated - 1

        return validated


def _int_spinner(bounds):
    """Spinner RangeEditor enforcing ``(low, high)`` integer bounds."""
    return RangeEditor(
        low=bounds[0],
        high=bounds[1],
        mode="spinner",
        auto_set=True,
    )


class ImageViewerPreferences(PreferencesHelper):
    """The image viewer's own preferences node."""

    preferences_path = Str(PREFERENCES_PATH)

    # Last scale calibration, used to seed an experiment that has none
    # (the seeded value is written into that experiment on first use).
    last_scale_metres_per_px = Float(
        0.0, desc="Metres per image pixel from the last calibration"
    )
    last_scale_unit = Str(DEFAULT_UNIT, desc="Unit the last calibration was entered in")

    # The user's saved fit equations, as JSON [{name, expression}, ...].
    # App-wide: an equation re-typed per experiment is not a preset.
    fit_presets = Str("", desc="Saved custom fit equations (JSON)")

    # The experiments the ROI Intensities pane plots, in order, as JSON
    # [{directory, label, align_to_run_start}, ...] — the viewer's own
    # among them. The pane's, not any experiment's: switching the viewer's
    # experiment never drops the others. Kept untouched while
    # always_show_current_experiment plots the viewer's alone, and plotted
    # again once that is off.
    plotted_experiments = Str("", desc="Experiments plotted in ROI Intensities (JSON)")

    # The ROI Intensities pane's "Always current" checkbox, edited there.
    always_show_current_experiment = Bool(
        True,
        desc="Plot only the experiment the image viewer shows, keeping the "
        "compared experiments for when this is off",
    )

    # SAM model for AI ROI detection. Weights are downloaded on demand
    # (cancellable dialog); cancel reverts this. The DirectML (GPU)
    # onnxruntime build encodes ~3x faster; Help > Install AI ROI Support
    # adds it on Windows. Without it the encoder stays on CPU.
    ai_use_gpu = Bool(
        True, desc="Run the SAM encoder on the GPU (DirectML) when available"
    )
    ai_model = Str(DEFAULT_AI_MODEL, desc="SAM model for AI ROI detection")

    # Where the reusable experiment tags were kept, as JSON {name: colour},
    # before they had their own file (TAG_CATALOGUE_FILENAME): read only to
    # move them there, once, then cleared. Once that file exists this is
    # never read, so a stale copy another process saves back cannot return.
    tag_catalogue = Str(
        "", desc="Reusable experiment tags and colours, before their own file"
    )

    # The Experiments section's delete button. Its warning dialog's "don't
    # ask again" checkbox clears this; the preferences tab turns it back on.
    confirm_experiment_delete = Bool(
        True, desc="Ask before deleting an experiment folder"
    )

    # Display window. Edited from the viewer pane's own toolbar —
    # deliberately NOT on the preferences tab.
    auto_contrast = Bool(True, desc="Auto-contrast the image viewer display window")
    window_min = Float(
        0, desc="Manual display-window minimum (used when auto-contrast is off)"
    )
    window_max = Float(
        10000, desc="Manual display-window maximum (used when auto-contrast is off)"
    )

    # The file types the Experiments section's File type filter hides
    # (unticked there): a type not listed shows, so one an experiment adds
    # later shows by default.
    hidden_file_types = List(
        Str, desc="Image file types hidden from the image lists (unticked)"
    )

    # The Experiments section's Folder depth filter: a FOLDER_DEPTH_CHOICES
    # value, how many folder levels below the browsed folder are searched
    # for images.
    folder_depth = Str(
        FOLDER_DEPTH_ANY,
        desc="Folder levels below the browsed folder searched for images",
    )

    # The Experiment Notes section's Autosave checkbox, edited there.
    autosave_notes = Bool(
        True,
        desc="Save experiment and image notes once typing pauses, not only on "
        "Save (showing other notes or closing saves them either way)",
    )

    # The perspective window's device-outline alignment reference. Edited
    # from that window's own controls, not the preferences tab.
    device_outline_svg = Str(
        "", desc="Device SVG drawn over the perspective window ('' for none)"
    )
    device_outline_alpha = Int(
        DEVICE_OUTLINE_ALPHA_PCT, desc="Device outline opacity (percent)"
    )
    device_outline_color = Str(DEVICE_OUTLINE_COLOR, desc="Device outline colour")

    # Analysis defaults: starting values for a new session (AI and rim
    # traits apply when the analysis model is wired; ring and rolling-ball
    # apply only to experiments with no saved value in roi_config.json).
    ai_significance = Range(
        *AI_SIGNIFICANCE_BOUNDS,
        AI_SIGNIFICANCE_DEFAULT,
        desc="Default minimum Detect-all votes for a candidate to survive",
    )
    ai_min_size = Range(
        0,
        AI_SIZE_FILTER_CEILING_PX,
        AI_MIN_SIZE_DEFAULT_PX,
        desc="Default minimum droplet mean diameter (px)",
    )
    ai_max_size = Range(
        0,
        AI_SIZE_FILTER_CEILING_PX,
        AI_MAX_SIZE_DEFAULT_PX,
        desc="Default maximum droplet mean diameter (px)",
    )
    ai_drift_interval = Range(
        *AI_DRIFT_CHECK_INTERVAL_BOUNDS,
        AI_DRIFT_CHECK_INTERVAL_DEFAULT,
        desc="Default frames between AI drift re-checks",
    )
    rim_width_px = Range(
        *RIM_WIDTH_BOUNDS_PX,
        RIM_WIDTH_PX_DEFAULT,
        desc="Default droplet bright-rim width (px) for rim tracing",
    )
    rim_search_px = Range(
        *RIM_SEARCH_BOUNDS_PX,
        RIM_SEARCH_PX_DEFAULT,
        desc="Default frame-to-frame rim search window (px)",
    )
    ring_gap_px = Range(
        *RING_GAP_BOUNDS_PX,
        RING_GAP_PX,
        desc="Default gap (px) between an ROI and its background ring",
    )
    ring_thickness_px = Range(
        *RING_THICKNESS_BOUNDS_PX,
        RING_THICKNESS_PX,
        desc="Default background ring thickness (px)",
    )
    rolling_ball_radius_px = Range(
        *ROLLING_BALL_RADIUS_BOUNDS_PX,
        ROLLING_BALL_RADIUS_PX,
        desc="Default rolling-ball flattening radius (px)",
    )

    @observe("ai_min_size")
    def _keep_max_size_at_or_above_min(self, event):
        if self.ai_max_size < event.new:
            self.ai_max_size = event.new

    @observe("ai_max_size")
    def _keep_min_size_at_or_below_max(self, event):
        if self.ai_min_size > event.new:
            self.ai_min_size = event.new

    # Detection quality: parameters that affect SAM detection, clipping
    # skips, and rim tracing results (snapshotted on the GUI thread when a
    # job starts).
    ai_normalize_low_percentile = Range(
        *AI_NORMALIZE_LOW_BOUNDS,
        AI_NORMALIZE_LOW_PERCENTILE,
        desc="Low percentile bound for SAM input contrast stretch",
    )
    ai_normalize_high_percentile = Range(
        *AI_NORMALIZE_HIGH_BOUNDS,
        AI_NORMALIZE_HIGH_PERCENTILE,
        desc="High percentile bound for SAM input contrast stretch",
    )
    ai_detect_grid_target_points = Range(
        *AI_DETECT_GRID_POINTS_BOUNDS,
        AI_DETECT_GRID_TARGET_POINTS,
        desc="Target prompt count for Detect-all grid sweep",
    )
    ai_detect_min_mask_area_px = Range(
        *AI_DETECT_MIN_MASK_AREA_BOUNDS_PX,
        AI_DETECT_MIN_MASK_AREA_PX,
        desc="Minimum mask area (px) accepted by Detect-all",
    )
    ai_detect_max_mask_area_fraction = Range(
        *AI_DETECT_MAX_MASK_AREA_FRACTION_BOUNDS,
        AI_DETECT_MAX_MASK_AREA_FRACTION,
        desc="Maximum fraction of the frame area a Detect-all mask may cover",
    )
    rim_gap_seconds = Range(
        *RIM_GAP_SECONDS_BOUNDS,
        RIM_GAP_SECONDS,
        desc="Capture gap (s) that widens the rim tracer search window",
    )
    rim_gap_search_px = Range(
        *RIM_GAP_SEARCH_BOUNDS_PX,
        RIM_GAP_SEARCH_PX,
        desc="Widened rim search window (px) after a long gap or drawn shape",
    )
    # Odd-only centred window: an even input is rounded up to the next odd
    # integer (within 1..21) by _OddRange so the median stays centred.
    rim_smooth_frames = _OddRange(
        *RIM_SMOOTH_FRAMES_BOUNDS,
        RIM_SMOOTH_FRAMES,
        desc="Odd frame count for the rim tracer temporal median",
    )
    clip_saturated_fraction = Range(
        *CLIP_SATURATED_FRACTION_BOUNDS,
        CLIP_SATURATED_FRACTION,
        desc="Minimum saturated pixel fraction in a seed window to skip a droplet",
    )
    clip_neighborhood_half_px = Range(
        *CLIP_NEIGHBORHOOD_HALF_BOUNDS_PX,
        CLIP_NEIGHBORHOOD_HALF_PX,
        desc="Half-width (px) of the saturation inspection window around a seed",
    )

    # Performance (advanced): encoder work width, cache sizing, and worker
    # concurrency. Applied on the next detection, tracking, or batch run.
    ai_encode_work_width_px = Range(
        *AI_ENCODE_WORK_WIDTH_BOUNDS_PX,
        AI_ENCODE_WORK_WIDTH_PX,
        desc="Width (px) frames are downscaled to before SAM encoding",
    )
    ai_cache_size = Range(
        *AI_CACHE_SIZE_BOUNDS,
        AI_CACHE_SIZE,
        desc="Number of frame embeddings kept in the SAM cache",
    )
    ai_decode_max_workers = Range(
        *AI_DECODE_MAX_WORKERS_BOUNDS,
        AI_DECODE_MAX_WORKERS,
        desc="Maximum concurrent SAM decoder threads",
    )
    roi_batch_protocol_workers = Range(
        *ROI_BATCH_PROTOCOL_WORKERS_BOUNDS,
        ROI_BATCH_PROTOCOL_WORKERS,
        desc="Maximum concurrent ROI batch images while a protocol is running",
    )


def analysis_preference_bounds():
    """{name: (low, high)}: the inclusive bounds of every analysis
    preference in ANALYSIS_PREFERENCE_NAMES, as its Range declares them."""
    size_filter_bounds = (0, AI_SIZE_FILTER_CEILING_PX)
    bounds = {
        "ai_significance": AI_SIGNIFICANCE_BOUNDS,
        "ai_min_size": size_filter_bounds,
        "ai_max_size": size_filter_bounds,
        "ai_drift_interval": AI_DRIFT_CHECK_INTERVAL_BOUNDS,
        "rim_width_px": RIM_WIDTH_BOUNDS_PX,
        "rim_search_px": RIM_SEARCH_BOUNDS_PX,
        "ring_gap_px": RING_GAP_BOUNDS_PX,
        "ring_thickness_px": RING_THICKNESS_BOUNDS_PX,
        "rolling_ball_radius_px": ROLLING_BALL_RADIUS_BOUNDS_PX,
        "ai_normalize_low_percentile": AI_NORMALIZE_LOW_BOUNDS,
        "ai_normalize_high_percentile": AI_NORMALIZE_HIGH_BOUNDS,
        "ai_detect_grid_target_points": AI_DETECT_GRID_POINTS_BOUNDS,
        "ai_detect_min_mask_area_px": AI_DETECT_MIN_MASK_AREA_BOUNDS_PX,
        "ai_detect_max_mask_area_fraction": AI_DETECT_MAX_MASK_AREA_FRACTION_BOUNDS,
        "rim_gap_seconds": RIM_GAP_SECONDS_BOUNDS,
        "rim_gap_search_px": RIM_GAP_SEARCH_BOUNDS_PX,
        "rim_smooth_frames": RIM_SMOOTH_FRAMES_BOUNDS,
        "clip_saturated_fraction": CLIP_SATURATED_FRACTION_BOUNDS,
        "clip_neighborhood_half_px": CLIP_NEIGHBORHOOD_HALF_BOUNDS_PX,
        "ai_encode_work_width_px": AI_ENCODE_WORK_WIDTH_BOUNDS_PX,
        "ai_cache_size": AI_CACHE_SIZE_BOUNDS,
        "ai_decode_max_workers": AI_DECODE_MAX_WORKERS_BOUNDS,
        "roi_batch_protocol_workers": ROI_BATCH_PROTOCOL_WORKERS_BOUNDS,
    }

    return {name: tuple(low_high) for name, low_high in bounds.items()}


def migrate_legacy_preferences(preferences):
    """Copy the settings the fluorescence plugin used to own into this
    node, once: only keys the new node has never stored are filled, so
    later edits are never overwritten."""
    migrated = []

    for trait_name, legacy_key in LEGACY_PREFERENCE_KEYS.items():
        key = f"{PREFERENCES_PATH}.{trait_name}"
        legacy_value = preferences.get(legacy_key)

        if legacy_value is not None and preferences.get(key) is None:
            preferences.set(key, legacy_value)
            migrated.append(trait_name)

    if migrated:
        preferences.flush()
        logger.info(f"Migrated image viewer preferences: {', '.join(migrated)}")


image_viewer_tab = PreferencesCategory(
    id=f"{PREFERENCES_PATH}.preferences",
    name="Image Viewer",
)


class ImageViewerPreferencesPane(PreferencesPane):
    """The Image Viewer preferences tab."""

    model_factory = ImageViewerPreferences

    category = image_viewer_tab.id

    # EnumEditor's dict `values` sorts by the displayed string, so the
    # display label is prefixed with its AI_MODEL_OPTIONS index (shown
    # after the colon by the editor) to keep speed/accuracy pairs in
    # their declared order rather than alphabetical.
    ai_group = VGroup(
        create_item_label_group(
            "ai_model",
            label_text="AI ROI detection model",
            editor=EnumEditor(
                values={
                    name: f"{index}:{label}"
                    for index, (name, label) in enumerate(AI_MODEL_OPTIONS)
                }
            ),
        ),
        create_item_label_group(
            "ai_use_gpu",
            label_text="Run the SAM encoder on the GPU (DirectML)",
        ),
        label="AI ROI Detection",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    experiments_group = VGroup(
        create_item_label_group(
            "confirm_experiment_delete",
            label_text="Ask for confirmation before deleting an experiment folder",
        ),
        label="Experiments",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    analysis_defaults_group = VGroup(
        create_item_label_group(
            "ai_significance",
            label_text="AI significance",
            editor=_int_spinner(AI_SIGNIFICANCE_BOUNDS),
        ),
        create_item_label_group(
            "ai_min_size",
            label_text="AI min size (px)",
            editor=RangeEditor(
                low=0,
                high_name="ai_max_size",
                mode="spinner",
                auto_set=True,
            ),
        ),
        create_item_label_group(
            "ai_max_size",
            label_text="AI max size (px)",
            editor=RangeEditor(
                low_name="ai_min_size",
                high=AI_SIZE_FILTER_CEILING_PX,
                mode="spinner",
                auto_set=True,
            ),
        ),
        create_item_label_group(
            "ai_drift_interval",
            label_text="AI drift interval (frames)",
            editor=_int_spinner(AI_DRIFT_CHECK_INTERVAL_BOUNDS),
        ),
        create_item_label_group(
            "rim_width_px",
            label_text="Rim width (px)",
            editor=_int_spinner(RIM_WIDTH_BOUNDS_PX),
        ),
        create_item_label_group(
            "rim_search_px",
            label_text="Rim search (px)",
            editor=_int_spinner(RIM_SEARCH_BOUNDS_PX),
        ),
        create_item_label_group(
            "ring_gap_px",
            label_text="Background ring gap (px)",
            editor=_int_spinner(RING_GAP_BOUNDS_PX),
        ),
        create_item_label_group(
            "ring_thickness_px",
            label_text="Background ring width (px)",
            editor=_int_spinner(RING_THICKNESS_BOUNDS_PX),
        ),
        create_item_label_group(
            "rolling_ball_radius_px",
            label_text="Rolling-ball radius (px)",
            editor=_int_spinner(ROLLING_BALL_RADIUS_BOUNDS_PX),
        ),
        label="Analysis Defaults",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    detection_quality_group = VGroup(
        create_item_label_group(
            "ai_normalize_low_percentile",
            label_text="AI contrast low percentile",
            editor=DoubleSpinBoxEditor(
                low=AI_NORMALIZE_LOW_BOUNDS[0],
                high=AI_NORMALIZE_LOW_BOUNDS[1],
                decimals=1,
                step=0.5,
            ),
        ),
        create_item_label_group(
            "ai_normalize_high_percentile",
            label_text="AI contrast high percentile",
            editor=DoubleSpinBoxEditor(
                low=AI_NORMALIZE_HIGH_BOUNDS[0],
                high=AI_NORMALIZE_HIGH_BOUNDS[1],
                decimals=1,
                step=0.5,
            ),
        ),
        create_item_label_group(
            "ai_detect_grid_target_points",
            label_text="Detect-all grid points",
            editor=_int_spinner(AI_DETECT_GRID_POINTS_BOUNDS),
        ),
        create_item_label_group(
            "ai_detect_min_mask_area_px",
            label_text="Detect-all min mask area (px)",
            editor=_int_spinner(AI_DETECT_MIN_MASK_AREA_BOUNDS_PX),
        ),
        create_item_label_group(
            "ai_detect_max_mask_area_fraction",
            label_text="Detect-all max mask fraction",
            editor=DoubleSpinBoxEditor(
                low=AI_DETECT_MAX_MASK_AREA_FRACTION_BOUNDS[0],
                high=AI_DETECT_MAX_MASK_AREA_FRACTION_BOUNDS[1],
                decimals=2,
                step=0.05,
            ),
        ),
        create_item_label_group(
            "rim_gap_seconds",
            label_text="Rim gap trigger (s)",
            editor=_int_spinner(RIM_GAP_SECONDS_BOUNDS),
        ),
        create_item_label_group(
            "rim_gap_search_px",
            label_text="Rim gap search (px)",
            editor=_int_spinner(RIM_GAP_SEARCH_BOUNDS_PX),
        ),
        create_item_label_group(
            "rim_smooth_frames",
            label_text="Rim smoothing frames (odd)",
            editor=SteppedSpinEditor(
                low=RIM_SMOOTH_FRAMES_BOUNDS[0],
                high=RIM_SMOOTH_FRAMES_BOUNDS[1],
                step=2,
            ),
        ),
        create_item_label_group(
            "clip_saturated_fraction",
            label_text="Saturated fraction to skip a droplet",
            editor=DoubleSpinBoxEditor(
                low=CLIP_SATURATED_FRACTION_BOUNDS[0],
                high=CLIP_SATURATED_FRACTION_BOUNDS[1],
                decimals=2,
                step=0.01,
            ),
        ),
        create_item_label_group(
            "clip_neighborhood_half_px",
            label_text="Saturation window half-width (px)",
            editor=_int_spinner(CLIP_NEIGHBORHOOD_HALF_BOUNDS_PX),
        ),
        label="Detection Quality",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    performance_group = VGroup(
        Label("Changes apply to the next detection or tracking run."),
        create_item_label_group(
            "ai_encode_work_width_px",
            label_text="AI working width (px)",
            editor=_int_spinner(AI_ENCODE_WORK_WIDTH_BOUNDS_PX),
        ),
        create_item_label_group(
            "ai_cache_size",
            label_text="Embedding cache frames",
            editor=_int_spinner(AI_CACHE_SIZE_BOUNDS),
        ),
        create_item_label_group(
            "ai_decode_max_workers",
            label_text="AI decode threads",
            editor=_int_spinner(AI_DECODE_MAX_WORKERS_BOUNDS),
        ),
        create_item_label_group(
            "roi_batch_protocol_workers",
            label_text="Protocol-run batch workers",
            editor=_int_spinner(ROI_BATCH_PROTOCOL_WORKERS_BOUNDS),
        ),
        label="Performance (Advanced)",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    view = View(
        experiments_group,
        ai_group,
        analysis_defaults_group,
        detection_quality_group,
        performance_group,
        Item("_"),  # Separator to space this out from further contributions.
        resizable=True,
    )
