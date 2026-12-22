# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the Image Viewer methods outside callers (the MCP plugin) use
instead of reaching into private members."""

# Standard library imports.
import math
from types import SimpleNamespace

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from image_viewer.analysis.curve_fit import FitResult
from image_viewer.analysis.plot_pane import RoiPlotCanvas
from image_viewer.analysis.roi_controller import RoiAnalysisController
from image_viewer.analysis.roi_model import AnalysisSession, Roi, RoiAnalysisModel
from image_viewer.analysis.roi_store import load_session, save_session
from image_viewer.consts import ANALYSIS_PREFERENCE_NAMES
from image_viewer.model import ImageViewerModel
from image_viewer.preferences import (
    ImageViewerPreferences,
    analysis_preference_bounds,
)


def _controller_on(experiment):
    viewer = ImageViewerModel()
    analysis = RoiAnalysisModel()
    controller = RoiAnalysisController(viewer_model=viewer, analysis_model=analysis)
    viewer.browsed_directory = str(experiment)

    return controller


def _roi(roi_id):
    return Roi(
        roi_id=roi_id,
        name=roi_id,
        kind="ellipse",
        geometry=[10.0, 10.0, 5.0, 5.0, 0.0],
        base_anchor=1.0,
    )


def test_save_configuration_persists_the_rois(tmp_path, monkeypatch):
    save_session(tmp_path, AnalysisSession(rois=[_roi("a")]))
    controller = _controller_on(tmp_path)
    controller.session.rois.append(_roi("b"))
    controller.flush_stats(wait=True)
    writer = controller._store_writer
    submit = writer.submit
    kinds = []

    def record_submit(kind, directory, write, payload):
        kinds.append(kind)
        submit(kind, directory, write, payload)

    monkeypatch.setattr(writer, "submit", record_submit)

    controller.save_configuration()
    writer.flush()

    assert kinds == ["config"]
    assert [roi.roi_id for roi in load_session(tmp_path).rois] == ["a", "b"]


def test_clear_stats_empties_the_cache_and_persists_it(tmp_path, monkeypatch):
    controller = _controller_on(tmp_path)
    session = controller.session
    session.stats = {"key": {"mean": 1.0}}
    revision = session.stats_revision
    submitted = []
    monkeypatch.setattr(
        controller._store_writer,
        "submit",
        lambda kind, directory, writer, payload: submitted.append((kind, payload)),
    )

    controller.clear_stats()

    assert session.stats == {}
    assert session.stats_revision == revision + 1
    assert submitted == [("stats", {})]


def test_fit_result_as_plain_data_drops_callables_and_non_finite_values():
    fit = FitResult(
        method="sigmoid",
        params={"a": 1.5, "b": math.nan, "c": 2},
        equation="y = ...",
        expression="x",
        r_squared=0.98,
        predict=lambda t: t,
        inflection=math.inf,
        fitted_start=0.0,
        fitted_end=10.0,
    )

    assert fit.as_plain_data() == {
        "method": "sigmoid",
        "equation": "y = ...",
        "expression": "x",
        "r_squared": 0.98,
        "inflection": None,
        "params": {"a": 1.5, "c": 2.0},
        "fitted_start": 0.0,
        "fitted_end": 10.0,
        "auto_seeded": False,
    }


def test_canvas_fits_snapshot_is_plain_data_of_fitted_curves():
    fit = FitResult(method="linear", params={"m": 2.0}, r_squared=1.0)
    roi = SimpleNamespace(roi_id="roi_1")
    canvas = SimpleNamespace(
        _fits={("live", "roi_1"): (roi, "ROI 1", fit, None), "unfitted": None}
    )

    snapshot = RoiPlotCanvas.fits_snapshot(canvas)

    assert list(snapshot) == [str(("live", "roi_1"))]
    entry = snapshot[str(("live", "roi_1"))]
    assert entry["roi_id"] == "roi_1"
    assert entry["roi_name"] == "ROI 1"
    assert entry["method"] == "linear"
    assert entry["params"] == {"m": 2.0}


def test_analysis_preference_bounds_match_each_range_declaration():
    bounds = analysis_preference_bounds()
    preferences = ImageViewerPreferences(preferences=Preferences())

    assert set(bounds) == set(ANALYSIS_PREFERENCE_NAMES)

    for name in ANALYSIS_PREFERENCE_NAMES:
        handler = preferences.trait(name).handler

        assert bounds[name] == (handler._low, handler._high), name
