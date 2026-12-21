# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Persistence for the ROI analysis: the per-experiment session config
(roi_config.json v2 — ROIs with styles, plot stat, figure settings),
the computed-stats store (roi_stats.json), and the intensity CSV
export. Qt-free, pure file IO."""

# Standard library imports.
import csv
import json
import math
import os
import tempfile
from pathlib import Path

# Local imports.
from .consts import (
    ANALYSIS_DIR_NAME,
    AREA_NORMALIZED_STATS,
    FIT_EQUATIONS_FILENAME,
    MEASURE_INSIDE_PERCENT_DEFAULT,
    OUTLINE_STATS_PREFIX,
    ROI_CONFIG_FILENAME,
    ROI_STATS_FILENAME,
    SHAPE_STATS,
)
from .curve_fit import FIT_METHODS
from .plot_series import normalized_series, roi_stat_values
from .roi_compute import STAT_NAMES
from .roi_geometry import normalize
from .roi_model import (
    AnalysisSession,
    BackgroundRing,
    CustomPoint,
    FigureSettings,
    PerspectiveCorrection,
    Roi,
    RoiStyle,
    RollingBall,
    ScaleCalibration,
)
from .temperature_style import SensorStyle, TemperaturePlotStyle

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Persisted FigureSettings fields (also the tolerated-missing set on
#: load, so older configs upgrade with defaults).
_FIGURE_FIELDS = (
    "x_auto",
    "x_min",
    "x_max",
    "y_auto",
    "y_min",
    "y_max",
    "export_format",
    "export_dpi",
    "fit_method",
    "custom_expression",
    "initial_guesses",
    "trim_poor_fit",
    "show_legend",
    "font_size",
    "bar_gap",
    "show_fit_equations",
    "show_second_derivative_max",
    "show_second_derivative_min",
    "show_second_derivative_zero",
    "second_derivative_vline",
    "second_derivative_hline",
    "second_derivative_coords",
    "view_mode",
    "histogram_channel_mode",
    "histogram_bins",
    "histogram_clip_percent",
    "histogram_intensity_filter",
    "histogram_intensity_min",
    "histogram_intensity_max",
    "histogram_count_filter",
    "histogram_count_min",
    "histogram_count_max",
    "histogram_fit",
    "histogram_show_median",
    "histogram_show_mean",
    "histogram_marker_alpha",
    "histogram_bar_alpha",
    "histogram_bar_fill",
    "histogram_fit_alpha",
    "histogram_fit_fill_alpha",
    "histogram_x_magnify",
    "histogram_x_pivot_auto",
    "histogram_x_pivot",
    "flip_actual_expected",
    "compare_second_derivative_max",
    "compare_second_derivative_min",
    "trend_method",
    "log_x",
    "log_y",
    "normalize",
    "subtract_first",
    "subtract_background_ref",
    "area_fit_method",
    "remove_outliers",
    "outlier_threshold",
    "outlier_window",
    "interpolate_gaps",
    "show_excluded_points",
    "smooth_method",
    "savgol_window",
    "savgol_order",
    "butter_order",
    "butter_cutoff",
    "x_axis",
    "time_unit",
    "heater_sensor",
    "heater_window_ms",
    "temperature_expression",
    "show_method_group",
    "show_metrics_group",
    "show_custom_points_group",
)
ROI_STYLE_FIELDS = (
    "color",
    "line_style",
    "line_width",
    "line_alpha",
    "marker",
    "marker_size",
    "visible",
    "alpha",
)

#: Persisted TemperaturePlotStyle fields and, per sensor row,
#: SensorStyle fields (both tolerated-missing on load, and the whole
#: block too, so a config written before the style opens with its
#: defaults).
_TEMPERATURE_STYLE_FIELDS = (
    "line_color",
    "line_style",
    "line_width",
    "line_alpha",
    "capture_marker",
    "capture_size",
    "capture_color_follows_line",
    "capture_color",
    "capture_alpha",
    "excluded_size",
    "excluded_alpha",
    "show_legend",
)
_SENSOR_STYLE_FIELDS = (
    "sensor",
    "visible",
    "color",
    "line_style",
    "line_width",
    "alpha",
)

#: Persisted ScaleCalibration fields (tolerated-missing on load, so a
#: config written before the scale bar opens uncalibrated).
_SCALE_FIELDS = ("metres_per_pixel", "value", "unit")

#: Persisted BackgroundRing fields (tolerated-missing on load, so a
#: config written before the measured share existed measures all of
#: each ROI).
_RING_FIELDS = ("gap_px", "thickness_px", "inside_percent", "show_on_canvas")

#: Persisted RollingBall fields (tolerated-missing on load, so a config
#: written before the ball existed opens with it off).
_BALL_FIELDS = ("enabled", "radius_px", "show_reference")

#: Persisted PerspectiveCorrection fields (tolerated-missing on load, so a
#: config written before the correction existed opens without one).
_PERSPECTIVE_FIELDS = ("enabled", "source_quad", "target_quad")


def _temperature_expression_from_linear(slope, intercept):
    """The temperature_expression equivalent to an old config's linear
    calibration, which mapped the other way (expected = slope * actual
    + intercept), so its inverse. A zero slope would collapse the axis
    to gaps, so it falls back to the identity instead."""
    if slope == 1.0 and intercept == 0.0:
        return "x"

    if slope == 0.0:
        logger.warning(
            f"Ignoring a temperature calibration with slope {slope} and "
            f"intercept {intercept}: it has no inverse"
        )

        return "x"

    return f"(x - {intercept})/{slope}"


def _temperature_style_payload(style):
    """The temperature view's style as JSON-ready data — every sensor
    row, the ones the loaded log lacks included."""
    payload = {name: getattr(style, name) for name in _TEMPERATURE_STYLE_FIELDS}
    payload["sensors"] = [
        {name: getattr(row, name) for name in _SENSOR_STYLE_FIELDS}
        for row in style.sensors
    ]

    return payload


def _temperature_style_from(stored, path):
    """A TemperaturePlotStyle from its saved block (absent: defaults).
    An unreadable sensor row is skipped, not the whole style."""
    style = TemperaturePlotStyle()
    style.trait_set(
        **{name: stored[name] for name in _TEMPERATURE_STYLE_FIELDS if name in stored}
    )

    for entry in stored.get("sensors", []):
        try:
            style.sensors.append(
                SensorStyle(
                    **{
                        name: entry[name]
                        for name in _SENSOR_STYLE_FIELDS
                        if name in entry
                    }
                )
            )
        except Exception as error:
            logger.warning(f"Skipping unreadable sensor style in {path}: {error}")

    return style


def analysis_directory(experiment_directory) -> Path:
    """The experiment's analysis output folder, created on demand."""
    directory = Path(experiment_directory) / ANALYSIS_DIR_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _atomic_write_text(path, text, encoding=None):
    """Write ``text`` to a sibling temp file and atomically replace
    ``path`` so a crash or concurrent reader never sees a truncated
    file."""
    path = Path(path)
    tmp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)

        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

        raise


def _detach_value(value):
    """Recursively copy nested containers (including Traits list/dict
    wrappers) into plain Python objects so later GUI edits cannot mutate
    a snapshot handed to the background writer."""
    if isinstance(value, dict):
        return {key: _detach_value(item) for key, item in value.items()}

    if isinstance(value, list):
        return [_detach_value(item) for item in value]

    if isinstance(value, tuple):
        return tuple(_detach_value(item) for item in value)

    return value


def session_payload(session):
    """Plain-Python JSON-ready snapshot of ``session`` (safe to hand to
    an off-GUI writer thread without touching Traits objects off-thread)."""
    return {
        "version": 2,
        "plot_stat": session.plot_stat,
        "heater_log_dir": session.heater_log_dir,
        "figure": {
            name: _detach_value(getattr(session.figure, name))
            for name in _FIGURE_FIELDS
        },
        "scale": {
            name: _detach_value(getattr(session.scale, name)) for name in _SCALE_FIELDS
        },
        "ring": {
            name: _detach_value(getattr(session.ring, name)) for name in _RING_FIELDS
        },
        "ball": {
            name: _detach_value(getattr(session.ball, name)) for name in _BALL_FIELDS
        },
        "perspective": {
            name: _detach_value(getattr(session.perspective, name))
            for name in _PERSPECTIVE_FIELDS
        },
        "excluded_images": list(session.excluded_images),
        "area_fit_excluded_images": list(session.area_fit_excluded_images),
        "visibility_order": list(session.visibility_order),
        "temperature_style": _temperature_style_payload(session.temperature_style),
        "rois": [
            {
                "roi_id": roi.roi_id,
                "name": roi.name,
                "kind": roi.kind,
                "geometry": list(roi.geometry),
                "base_anchor": roi.base_anchor,
                "overrides": {
                    repr(anchor): list(geometry)
                    for anchor, geometry in roi.overrides.items()
                },
                "local_overrides": {
                    repr(capture_time): list(geometry)
                    for capture_time, geometry in roi.local_overrides.items()
                },
                "absent_at": list(roi.absent_at),
                "absent_from": roi.absent_from,
                "absent_until": roi.absent_until,
                "style": {name: getattr(roi.style, name) for name in ROI_STYLE_FIELDS},
                "is_background_ref": roi.is_background_ref,
                "expected_fastest_change": roi.expected_fastest_change,
                "expected_second_derivative_max": roi.expected_second_derivative_max,
                "expected_second_derivative_min": roi.expected_second_derivative_min,
                "is_negative": roi.is_negative,
            }
            for roi in session.rois
        ],
        "custom_points": [
            {"name": point.name, "actual": point.actual, "expected": point.expected}
            for point in session.custom_points
        ],
    }


def write_session_payload(experiment_directory, payload):
    """Serialize and atomically write a ``session_payload`` snapshot."""
    path = analysis_directory(experiment_directory) / ROI_CONFIG_FILENAME
    _atomic_write_text(path, json.dumps(payload, indent=2))


def save_session(experiment_directory, session):
    write_session_payload(experiment_directory, session_payload(session))


def save_roi_styles(experiment_directory, rois):
    """Write ``rois``' styles into the experiment's saved session and
    nothing else, for an experiment plotted but not open in the image
    viewer. The rest of the file is kept as it stands rather than
    re-saved from a loaded session, which load_session may have
    trimmed (it skips unreadable entries)."""
    path = analysis_directory(experiment_directory) / ROI_CONFIG_FILENAME

    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        logger.error(f"Could not read {path} to save ROI styles: {error}")

        return

    styles = {
        roi.roi_id: {name: getattr(roi.style, name) for name in ROI_STYLE_FIELDS}
        for roi in rois
    }
    entries = payload if isinstance(payload, list) else payload.get("rois", [])

    for entry in entries:
        if isinstance(entry, dict) and entry.get("roi_id") in styles:
            entry["style"] = styles[entry["roi_id"]]

    path.write_text(json.dumps(payload, indent=2))


def _without_rois(entries, roi_ids):
    """Saved ROI ``entries`` less those of ``roi_ids``."""
    return [
        entry
        for entry in entries
        if not (isinstance(entry, dict) and entry.get("roi_id") in roi_ids)
    ]


def delete_saved_rois(experiment_directory, roi_ids):
    """Remove the ROIs ``roi_ids`` from the experiment's saved session in
    one write and change nothing else, for an experiment plotted but not
    open in the image viewer — the file kept as it stands, as
    save_roi_styles keeps it. Their stats stay in the stats store, where
    a key naming no ROI is never read; a visibility_order naming one is
    filtered on load."""
    path = analysis_directory(experiment_directory) / ROI_CONFIG_FILENAME
    roi_ids = set(roi_ids)

    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        logger.error(f"Could not read {path} to delete ROIs {roi_ids}: {error}")

        return

    if isinstance(payload, list):
        payload = _without_rois(payload, roi_ids)
    else:
        payload["rois"] = _without_rois(payload.get("rois", []), roi_ids)

    path.write_text(json.dumps(payload, indent=2))
    logger.info(f"Deleted ROIs {sorted(roi_ids)} from {path}")


def _roi_from(entry):
    stored = entry.get("style", {})
    style = RoiStyle()
    style.trait_set(
        **{name: stored[name] for name in ROI_STYLE_FIELDS if name in stored}
    )

    # Saved before its lines had an opacity of their own, the ROI's one
    # alpha covered them too.
    if "line_alpha" not in stored and "alpha" in stored:
        style.line_alpha = stored["alpha"]

    kind, geometry = normalize(entry["kind"], entry["geometry"])
    return Roi(
        roi_id=entry["roi_id"],
        name=entry["name"],
        kind=kind,
        geometry=geometry,
        base_anchor=float(entry["base_anchor"]),
        overrides={
            float(anchor): normalize(kind, override)[1]
            for anchor, override in entry["overrides"].items()
        },
        # Absent in configs written before single-image shapes.
        local_overrides={
            float(capture_time): normalize(kind, override)[1]
            for capture_time, override in entry.get("local_overrides", {}).items()
        },
        # Absent in configs written before an ROI could be deleted from
        # one image alone.
        absent_at=[float(time) for time in entry.get("absent_at", [])],
        # Absent in configs written before the ranged deletions.
        absent_from=float(entry.get("absent_from", math.nan)),
        absent_until=float(entry.get("absent_until", math.nan)),
        # "is_standard" is what this was called before the
        # rename, and absent entirely in configs written before
        # the feature — where no ROI was one either way.
        is_background_ref=bool(
            entry.get("is_background_ref", entry.get("is_standard", False))
        ),
        # Absent in configs written before the actual-vs-expected view.
        expected_fastest_change=float(entry.get("expected_fastest_change", math.nan)),
        # Absent in configs written before the d² max/min comparison.
        expected_second_derivative_max=float(
            entry.get("expected_second_derivative_max", math.nan)
        ),
        expected_second_derivative_min=float(
            entry.get("expected_second_derivative_min", math.nan)
        ),
        # Absent in configs written before negative masks existed.
        is_negative=bool(entry.get("is_negative", False)),
        style=style,
    )


def _default_ring(defaults):
    """BackgroundRing seeded from ``defaults`` (or factory constants)."""
    if not defaults:
        return BackgroundRing()

    return BackgroundRing(
        **{
            field: defaults[key]
            for field, key in (
                ("gap_px", "ring_gap_px"),
                ("thickness_px", "ring_thickness_px"),
            )
            if key in defaults
        }
    )


def _default_ball(defaults):
    """RollingBall seeded from ``defaults`` (or factory constants)."""
    if not defaults or "rolling_ball_radius_px" not in defaults:
        return RollingBall()

    return RollingBall(radius_px=defaults["rolling_ball_radius_px"])


def _empty_session(experiment_directory, defaults=None):
    return AnalysisSession(
        directory=str(experiment_directory),
        ring=_default_ring(defaults),
        ball=_default_ball(defaults),
    )


def load_session(experiment_directory, defaults=None):
    """The experiment's saved analysis session; empty (with defaults)
    when absent or unreadable. Accepts the v1 format (a bare ROI list,
    no styles/figure) with defaults filling the rest. Optional
    ``defaults`` seeds ring/rolling-ball values only where the saved
    config lacks them — any saved value wins. One bad ROI entry or an
    invalid plot_stat/figure value is skipped/defaulted in place rather
    than discarding every other ROI already parsed."""
    session = _empty_session(experiment_directory, defaults)
    path = Path(experiment_directory) / ANALYSIS_DIR_NAME / ROI_CONFIG_FILENAME

    if not path.is_file():
        return session

    try:
        payload = json.loads(path.read_text())
        entries = payload if isinstance(payload, list) else payload["rois"]
    except Exception as error:
        logger.warning(f"Could not load ROI config {path}: {error}")

        return _empty_session(experiment_directory, defaults)

    rois = []
    for entry in entries:
        try:
            rois.append(_roi_from(entry))
        except Exception as error:
            logger.warning(f"Skipping unreadable ROI entry in {path}: {error}")
    session.rois = rois

    if isinstance(payload, dict):
        # Absent in configs written before custom points existed.
        custom_points = []

        for entry in payload.get("custom_points", []):
            try:
                custom_points.append(
                    CustomPoint(
                        name=str(entry["name"]),
                        actual=float(entry["actual"]),
                        expected=float(entry["expected"]),
                    )
                )
            except Exception as error:
                logger.warning(f"Skipping unreadable custom point in {path}: {error}")

        session.custom_points = custom_points

        try:
            session.temperature_style = _temperature_style_from(
                dict(payload.get("temperature_style", {})), path
            )
        except Exception as error:
            logger.warning(f"Ignoring invalid temperature style in {path}: {error}")

        try:
            session.excluded_images = [
                str(name) for name in payload.get("excluded_images", [])
            ]
        except Exception as error:
            logger.warning(f"Ignoring invalid excluded_images in {path}: {error}")

        try:
            session.area_fit_excluded_images = [
                str(name) for name in payload.get("area_fit_excluded_images", [])
            ]
        except Exception as error:
            logger.warning(
                f"Ignoring invalid area_fit_excluded_images in {path}: {error}"
            )

        # Removing an ROI leaves its id in the saved order; pruning to
        # the loaded ROIs drops it here.
        roi_ids = {roi.roi_id for roi in rois}

        try:
            stored_order = [
                str(roi_id) for roi_id in payload.get("visibility_order", [])
            ]
            session.visibility_order = [
                roi_id for roi_id in dict.fromkeys(stored_order) if roi_id in roi_ids
            ]
        except Exception as error:
            logger.warning(f"Ignoring invalid visibility_order in {path}: {error}")

        try:
            session.plot_stat = payload.get("plot_stat", "mean")
        except Exception as error:
            logger.warning(f"Ignoring invalid plot_stat in {path}: {error}")
        try:
            session.heater_log_dir = str(payload.get("heater_log_dir", ""))
        except Exception as error:
            logger.warning(f"Ignoring invalid heater_log_dir in {path}: {error}")
        try:
            figure = FigureSettings()
            stored = dict(payload.get("figure", {}))
            # Renamed from "standard": a reference is what it is, and
            # a config written before the rename still means it.
            if (
                "subtract_background_ref" not in stored
                and "subtract_standard" in stored
            ):
                stored["subtract_background_ref"] = stored["subtract_standard"]
            # A config written before the expression stored a linear
            # calibration; it still means the same mapping.
            if "temperature_expression" not in stored and (
                "temperature_slope" in stored or "temperature_intercept" in stored
            ):
                stored["temperature_expression"] = _temperature_expression_from_linear(
                    stored.get("temperature_slope", 1.0),
                    stored.get("temperature_intercept", 0.0),
                )

            # A config written before the curve choice stored an on/off
            # area_fit; on meant the straight line.
            if "area_fit_method" not in stored and stored.get("area_fit") is True:
                stored["area_fit_method"] = "linear"

            if stored.get("area_fit_method", "none") not in FIT_METHODS:
                logger.warning(
                    f"Ignoring invalid area_fit_method in {path}: "
                    f"{stored['area_fit_method']!r}"
                )
                stored["area_fit_method"] = "none"

            figure.trait_set(
                **{name: stored[name] for name in _FIGURE_FIELDS if name in stored}
            )
            session.figure = figure
        except Exception as error:
            logger.warning(f"Ignoring invalid figure settings in {path}: {error}")
        try:
            scale = ScaleCalibration()
            scale.trait_set(
                **{
                    name: payload.get("scale", {})[name]
                    for name in _SCALE_FIELDS
                    if name in payload.get("scale", {})
                }
            )
            session.scale = scale
        except Exception as error:
            logger.warning(f"Ignoring invalid scale settings in {path}: {error}")
        try:
            ring = _default_ring(defaults)
            stored_ring = payload.get("ring", {})
            ring.trait_set(
                **{
                    name: stored_ring[name]
                    for name in _RING_FIELDS
                    if name in stored_ring
                }
            )
            session.ring = ring
        except Exception as error:
            logger.warning(f"Ignoring invalid ring settings in {path}: {error}")

        try:
            ball = _default_ball(defaults)
            stored_ball = payload.get("ball", {})
            ball.trait_set(
                **{
                    name: stored_ball[name]
                    for name in _BALL_FIELDS
                    if name in stored_ball
                }
            )
            session.ball = ball
        except Exception as error:
            logger.warning(f"Ignoring invalid rolling-ball settings in {path}: {error}")
        try:
            stored = payload.get("perspective", {})
            perspective = PerspectiveCorrection(enabled=stored.get("enabled", False))

            # JSON hands the points back as lists; the traits hold tuples.
            for name in ("source_quad", "target_quad"):
                points = [tuple(point) for point in stored.get(name, [])]
                perspective.trait_set(**{name: points})

            session.perspective = perspective
        except Exception as error:
            logger.warning(f"Ignoring invalid perspective settings in {path}: {error}")

    return session


def _relative_to(experiment_directory, path):
    """``path`` written against the experiment folder where it sits
    inside it — shorter, and it survives the folder being moved or
    copied, which an absolute path in a cache does not."""
    try:
        return Path(path).relative_to(Path(experiment_directory)).as_posix()
    except ValueError:
        return str(path)


def save_roi_stats(experiment_directory, stats):
    """The computed-stats store, grouped by image and one measurement
    per line (json allows the NaN literal, which Python's parser reads
    back, so this stays lossless).

    Grouped because the flat form repeated every image's path and mtime
    once per ROI per settings combination — on a 12-image experiment
    that was the same 126-character path written 48 times, a fifth of
    the file. One measurement per line rather than pretty-printed
    throughout: the record is the unit worth reading, and a file of one
    record per line can be scanned, grepped and diffed."""
    grouped = {}
    for key, value in stats.items():
        path, mtime, roi_id, kind, geometry, correction = key
        grouped.setdefault((path, mtime), []).append(
            {
                "roi_id": roi_id,
                "kind": kind,
                "geometry": list(geometry),
                "correction": list(correction),
                "stats": value,
            }
        )
    lines = ["{", '  "version": 2,', '  "images": [']
    images = sorted(grouped)
    for index, (path, mtime) in enumerate(images):
        file = _relative_to(experiment_directory, path)
        lines.append("    {")
        lines.append(f'      "file": {json.dumps(file)},')
        lines.append(f'      "mtime": {json.dumps(mtime)},')
        lines.append('      "measurements": [')
        measurements = grouped[(path, mtime)]
        for position, measurement in enumerate(measurements):
            comma = "," if position < len(measurements) - 1 else ""
            lines.append("        " + json.dumps(measurement) + comma)
        lines.append("      ]")
        lines.append("    }" + ("," if index < len(images) - 1 else ""))
    lines.append("  ]")
    lines.append("}")
    path = analysis_directory(experiment_directory) / ROI_STATS_FILENAME
    _atomic_write_text(path, "\n".join(lines) + "\n", encoding="utf-8")


def _stats_key(entry):
    """The cache key a stats entry answers to, migrated the same way
    the ROI it belongs to is — so intensities computed before shapes
    could rotate keep matching after."""
    kind, geometry = normalize(entry["kind"], entry["geometry"])
    # An entry without a ring predates the annulus: its outline stats
    # came from a stroke straddling the boundary, so None here keeps it
    # from ever matching a current key.
    ring = entry.get("ring")
    if ring is not None and len(ring) < 3:
        # Written before the rolling ball existed, which is to say it
        # was computed with no ball — radius 0, exactly what a current
        # key carries when the ball is off. Padding rather than
        # discarding keeps every stored intensity valid.
        ring = list(ring) + [0]
    if ring is not None and len(ring) < 4:
        # Written before the perspective correction existed: measured
        # unwarped, which is what a current key carries when it is off.
        ring = list(ring) + [()]
    if ring is not None and len(ring) < 5:
        # Written before negative masks existed: measured with none,
        # which is what a current key carries for an image without one.
        ring = list(ring) + [()]
    if ring is not None and len(ring) < 6:
        # Written before the measured share existed: measured over the
        # whole ROI, which is what a current key carries at 100%.
        ring = list(ring) + [MEASURE_INSIDE_PERCENT_DEFAULT]
    if ring is not None:
        # The perspective matrix and the negative masks come back from
        # JSON as lists.
        negatives = tuple((kind, tuple(geometry)) for kind, geometry in ring[4])
        ring = list(ring[:3]) + [tuple(ring[3]), negatives, ring[5]]
    return (
        entry["path"],
        float(entry["mtime"]),
        entry["roi_id"],
        kind,
        tuple(geometry),
        tuple(ring) if ring is not None else None,
    )


def _flatten_images(experiment_directory, images):
    """The grouped (version 2) form read back as the flat entries
    _stats_key understands, with each file resolved against the
    experiment folder it was written relative to."""
    for image in images:
        # Relative entries are resolved against the folder they were
        # written under; an absolute one is a file that lives outside
        # it and is stored, and used, as it stands.
        stored = Path(image["file"])
        path = stored if stored.is_absolute() else Path(experiment_directory) / stored
        for measurement in image["measurements"]:
            yield {
                "path": str(path),
                "mtime": image["mtime"],
                "roi_id": measurement["roi_id"],
                "kind": measurement["kind"],
                "geometry": measurement["geometry"],
                "ring": measurement["correction"],
                "stats": measurement["stats"],
            }


def load_roi_stats(experiment_directory) -> dict:
    """The persisted stats store, {} when absent/unreadable/unknown
    version. Entries that no longer match anything (moved ROI, changed
    file) are simply never looked up — invalidation stays automatic.

    Reads the flat version-1 form as well, so an experiment measured
    before the file was grouped keeps its numbers."""
    path = Path(experiment_directory) / ANALYSIS_DIR_NAME / ROI_STATS_FILENAME
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        version = payload["version"]
        if version == 1:
            entries = payload["entries"]
        elif version == 2:
            entries = _flatten_images(experiment_directory, payload["images"])
        else:
            logger.warning(f"Unknown ROI stats version in {path}")
            return {}
        keyed = ((_stats_key(entry), entry["stats"]) for entry in entries)
        # An entry predating the background annulus can never match a
        # current key, and carrying it would break the next save (its
        # ring is None). Drop it here instead.
        return {key: stats for key, stats in keyed if key[5] is not None}
    except Exception as error:
        logger.warning(f"Could not load ROI stats {path}: {error}")
        return {}


#: Per-ROI CSV columns, in order: interior stats, outline stats, then
#: the values derived from the pixel count and the scale (the
#: area-normalised means measured from the file's first row with a
#: pixel count, as the plot measures them from its first analysed
#: image), then the droplet-shape quantities (SHAPE_STATS).
CSV_STAT_COLUMNS = tuple(STAT_NAMES) + tuple(
    OUTLINE_STATS_PREFIX + name for name in STAT_NAMES
)
CSV_DERIVED_COLUMNS = (
    "area",
    "integrated",
    "bg_integrated",
    "per_area",
    "bg_per_area",
    *AREA_NORMALIZED_STATS,
)


def _csv_cells(values):
    """Values as cells, blank where a value is NaN — the same empty
    cell an uncomputed image already writes."""
    return ["" if value != value else value for value in values]


def _roi_columns(
    rows, rois, stat, pixel_area, area_fit_method="none", area_fit_excluded=None
):
    """{roi_id: [value, ...]}: ``stat`` down the rows for each ROI, by
    the plot's own derivation — shape change included, whose reference
    is the ROI's first row with a droplet, and the area-normalised
    means' area from the ``area_fit_method`` curve fitted over the
    rows' ``elapsed_sec`` ("none" for the per-image area) while
    ``area_fit_excluded`` flags the rows it leaves out (None for none)."""
    area_fit = None

    if area_fit_method != "none":
        times = [row["elapsed_sec"] for row in rows]
        area_fit = (times, times, area_fit_excluded, area_fit_method)

    return {
        roi.roi_id: roi_stat_values(
            [row["stats"].get(roi.roi_id) for row in rows],
            stat,
            pixel_area,
            area_fit=area_fit,
        )
        for roi in rois
    }


def _normalised_columns(
    rows,
    rois,
    normalize_stat,
    pixel_area,
    area_fit_method="none",
    area_fit_excluded=None,
):
    """{roi_id: [cell, ...]} for the normalised column, run through the
    plot's own normaliser so a CSV column and its curve can never
    disagree."""
    series = {
        roi_id: (roi_id, list(range(len(rows))), values)
        for roi_id, values in _roi_columns(
            rows,
            rois,
            normalize_stat,
            pixel_area,
            area_fit_method,
            area_fit_excluded,
        ).items()
    }
    return {
        roi_id: _csv_cells(values)
        for roi_id, (_name, _elapsed, values) in normalized_series(series).items()
    }


def write_intensity_csv(
    csv_path,
    rows,
    rois,
    pixel_area=1.0,
    area_unit_label="px²",
    normalize_stat=None,
    correction=None,
    outliers=None,
    heater_sensor="",
    filter_column="filter",
    area_fit_method="none",
    area_fit_excluded=None,
):
    """One row per (image, ROI), blank cells where that pair has no
    computed stats. ``rows``: [{"filename", "time_utc", "elapsed_sec",
    "temperature_c", "capture_session", "filter",
    "stats": {roi_id: stats_dict}}, ...] — ``temperature_c`` is the
    heater log's reading at the capture (NaN when uncovered, written
    blank), measured by ``heater_sensor`` (recorded with the other
    settings so the column stays self-describing). ``filter_column``
    heads the image filter's column (e.g. "wavelength").
    ``pixel_area`` scales the derived size-aware columns; it is 1.0
    (px²) for an uncalibrated experiment. ``correction`` is the
    session's (gap, width, ball radius, perspective matrix, measured
    share), recorded on every row (the matrix as a 0/1
    perspective_corrected flag). ``area_fit_method``, one of
    FIT_METHODS, takes the area-normalised columns' area from the
    plot's fit of that curve ("none" keeps the per-image area; recorded
    as the area_fit column), leaving out the rows flagged in
    ``area_fit_excluded`` (one flag per row, None for none).

    Long rather than wide: the ROI is a VALUE in a column, not a prefix
    repeated across seventeen column names per ROI. Six ROIs used to
    mean 108 columns and every stat name spelled six times; here the
    width is fixed whatever the ROI count, each frame's ROIs sit
    together as a block, and a reader groups by ``roi`` or filters to
    one without counting columns. It is also what pandas, R and every
    plotting library want handed to them."""
    header = (
        [
            "index",
            "time_utc",
            "elapsed_sec",
            "temperature_c",
            "filename",
            "capture_session",
            filter_column,
            "roi",
            "is_background_ref",
        ]
        + list(CSV_STAT_COLUMNS)
        + [f"area_{area_unit_label}"]
        + list(CSV_DERIVED_COLUMNS[1:])
        + list(SHAPE_STATS)
    )
    if normalize_stat is not None:
        header += [f"{normalize_stat}_norm_pct"]
    # What the numbers were measured with. Constant down the file, but
    # it is the difference between two exports that otherwise look
    # identical, and it keeps a row self-describing once files are
    # concatenated.
    header += [
        "outlier",
        "ring_gap_px",
        "ring_width_px",
        "inside_pct",
        "ball_radius_px",
        "perspective_corrected",
        "area_fit",
        "heater_sensor",
    ]
    gap, width, ball, perspective, inside = (
        correction
        if correction is not None
        else (0, 0, 0, (), MEASURE_INSIDE_PERCENT_DEFAULT)
    )
    settings = [
        gap,
        width,
        inside,
        ball,
        int(bool(perspective)),
        area_fit_method,
        heater_sensor,
    ]
    normalised = (
        {}
        if normalize_stat is None
        else _normalised_columns(
            rows,
            rois,
            normalize_stat,
            pixel_area,
            area_fit_method,
            area_fit_excluded,
        )
    )
    # Every derived column is computed down the whole file per ROI: shape
    # change needs the ROI's first row as its reference.
    derived = {
        stat: {
            roi_id: _csv_cells(values)
            for roi_id, values in _roi_columns(
                rows, rois, stat, pixel_area, area_fit_method, area_fit_excluded
            ).items()
        }
        for stat in CSV_DERIVED_COLUMNS + SHAPE_STATS
    }
    # utf-8, not the platform default: the area header carries µ and ².
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for index, row in enumerate(rows):
            temperature = row.get("temperature_c", math.nan)
            shared = [
                index,
                row["time_utc"],
                row["elapsed_sec"],
                "" if temperature != temperature else temperature,
                row["filename"],
                row["capture_session"],
                row["filter"],
            ]
            for roi in rois:
                stats = row["stats"].get(roi.roi_id, {})
                record = shared + [roi.name, int(roi.is_background_ref)]
                record += [stats.get(stat, "") for stat in CSV_STAT_COLUMNS]
                record += [
                    derived[stat][roi.roi_id][index]
                    for stat in CSV_DERIVED_COLUMNS + SHAPE_STATS
                ]
                if normalize_stat is not None:
                    record += [normalised[roi.roi_id][index]]
                flags = (outliers or {}).get(roi.roi_id) or []
                record += [int(bool(flags[index])) if index < len(flags) else 0]
                writer.writerow(record + settings)


def write_expected_csv(csv_path, rows, unit, custom_points=()):
    """Write the Expected table, one row per ROI per compared landmark,
    then one per custom point.

    Parameters
    ----------
    csv_path : path-like
        The file to write.
    rows : iterable
        Objects with ``name``, ``label``, ``actual`` and ``expected`` —
        the table's ``ExpectedRow``s. ``label`` names the landmark
        (d² zero, max or min); ``actual`` is its x value on the fitted
        curve, NaN (a blank cell) for a ROI with no fit; ``expected`` is
        the user's value, equal to the actual while none is set.
    unit : str
        The x axis's unit (``x_quantity``), repeated on every row so the
        file stays self-describing.
    custom_points : iterable
        Objects with ``name``, ``actual`` and ``expected`` — the
        session's ``CustomPoint``s, written with "custom" as the metric.
    """
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["roi", "metric", "actual", "expected", "unit"])

        for row in rows:
            writer.writerow(
                [row.name, row.label] + _csv_cells([row.actual, row.expected]) + [unit]
            )

        for point in custom_points:
            writer.writerow(
                [point.name, "custom"]
                + _csv_cells([point.actual, point.expected])
                + [unit]
            )


def load_fit_equations(experiment_directory) -> dict:
    """The saved fitted parameters, {} when absent or unreadable:
    {equation: {roi name: {parameter: value}}}."""
    path = Path(experiment_directory) / ANALYSIS_DIR_NAME / FIT_EQUATIONS_FILENAME
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except Exception as error:
        logger.warning(f"Could not load fit equations {path}: {error}")
        return {}


def save_fit_equations(experiment_directory, equation, fits):
    """Record what ``equation`` fitted to, as
    {ROI: {"params": {...}, "r_squared": ..., "fitted_range_sec": ...,
    "trimmed": ...}}.

    The parameters sit under their own key rather than at the top of
    the ROI's dict: an equation is free to name a parameter anything,
    ``r_squared`` included, and a fitted value must never be mistaken
    for the quality of the fit that produced it.

    Keyed by the equation in symbolic form, so the file accumulates one
    entry per model tried on this experiment rather than only the last
    — fitting a sigmoid and then a custom decay leaves both, which is
    what makes the file worth keeping.

    The ROI sits between the equation and its parameters because every
    ROI is fitted separately: one equation, one parameter set each."""
    if not equation or not fits:
        return
    payload = load_fit_equations(experiment_directory)
    # The whole entry is replaced, not merged per ROI: it is the fit of
    # the ROIs that exist now, and a deleted one should not linger.
    payload[equation] = fits
    path = analysis_directory(experiment_directory) / FIT_EQUATIONS_FILENAME
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
