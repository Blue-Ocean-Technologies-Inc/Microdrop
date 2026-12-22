# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Immutable snapshot of the tunable analysis preferences for worker threads."""

# Standard library imports.
from collections import namedtuple

# Local imports.
from .consts import (
    AI_CACHE_SIZE,
    AI_DECODE_MAX_WORKERS,
    AI_DETECT_GRID_TARGET_POINTS,
    AI_DETECT_MAX_MASK_AREA_FRACTION,
    AI_DETECT_MIN_MASK_AREA_PX,
    AI_ENCODE_WORK_WIDTH_PX,
    AI_NORMALIZE_HIGH_PERCENTILE,
    AI_NORMALIZE_LOW_PERCENTILE,
    CLIP_NEIGHBORHOOD_HALF_PX,
    CLIP_SATURATED_FRACTION,
    RIM_GAP_SEARCH_PX,
    RIM_GAP_SECONDS,
    RIM_SMOOTH_FRAMES,
    ROI_BATCH_PROTOCOL_WORKERS,
)

#: Plain immutable snapshot of the tunable detection-quality and
#: performance preferences handed from GUI controllers to worker threads
#: so workers never touch HasTraits objects.
AnalysisSettings = namedtuple(
    "AnalysisSettings",
    (
        "ai_normalize_low_percentile",
        "ai_normalize_high_percentile",
        "ai_detect_grid_target_points",
        "ai_detect_min_mask_area_px",
        "ai_detect_max_mask_area_fraction",
        "rim_gap_seconds",
        "rim_gap_search_px",
        "rim_smooth_frames",
        "clip_saturated_fraction",
        "clip_neighborhood_half_px",
        "ai_encode_work_width_px",
        "ai_cache_size",
        "ai_decode_max_workers",
        "roi_batch_protocol_workers",
    ),
    defaults=(
        AI_NORMALIZE_LOW_PERCENTILE,
        AI_NORMALIZE_HIGH_PERCENTILE,
        AI_DETECT_GRID_TARGET_POINTS,
        AI_DETECT_MIN_MASK_AREA_PX,
        AI_DETECT_MAX_MASK_AREA_FRACTION,
        RIM_GAP_SECONDS,
        RIM_GAP_SEARCH_PX,
        RIM_SMOOTH_FRAMES,
        CLIP_SATURATED_FRACTION,
        CLIP_NEIGHBORHOOD_HALF_PX,
        AI_ENCODE_WORK_WIDTH_PX,
        AI_CACHE_SIZE,
        AI_DECODE_MAX_WORKERS,
        ROI_BATCH_PROTOCOL_WORKERS,
    ),
)


def analysis_settings_from(preferences):
    """Snapshot tunable detection-quality and performance preferences on
    the GUI thread into a plain immutable :class:`AnalysisSettings`."""
    return AnalysisSettings(
        **{field: getattr(preferences, field) for field in AnalysisSettings._fields}
    )
