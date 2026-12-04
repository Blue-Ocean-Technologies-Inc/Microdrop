# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The ROI Intensities pane's "Always current" checkbox: the live
experiment plotted alone, the compared set kept for when it is off."""

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from image_viewer.analysis import imported_experiments_controller
from image_viewer.analysis.imported_experiments_controller import (
    ImportedExperimentsController,
    ImportedExperimentsViewerController,
)
from image_viewer.analysis.imported_experiments_model import (
    ImportedExperimentsModel,
    payloads_as_text,
)
from image_viewer.analysis.roi_model import AnalysisSession, RoiAnalysisModel
from image_viewer.analysis.roi_store import save_session
from image_viewer.model import ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences


def _session(root, name):
    """The saved, empty analysis of an experiment folder made under
    ``root``."""
    folder = root / name
    folder.mkdir()
    session = AnalysisSession(directory=str(folder))
    save_session(session.directory, session)

    return session


def _plotted(tmp_path, always_current):
    """(viewer controller, live session, other session) with "yesterday"
    then the live "today" kept as the compared set. Observers hold their
    controller weakly: keep the returned one."""
    live = _session(tmp_path, "today")
    other = _session(tmp_path, "yesterday")
    preferences = ImageViewerPreferences(preferences=Preferences())
    preferences.plotted_experiments = payloads_as_text(
        [{"directory": other.directory}, {"directory": live.directory}]
    )
    preferences.always_show_current_experiment = always_current
    viewer = ImageViewerModel(preferences=preferences)
    model = ImportedExperimentsModel(analysis=RoiAnalysisModel(session=live))
    controller = ImportedExperimentsViewerController(viewer_model=viewer, model=model)

    return controller, live, other


def _directories(model):
    return [experiment.directory for experiment in model.experiments]


def test_always_current_plots_the_live_one_and_keeps_the_compared_set(tmp_path):
    controller, live, other = _plotted(tmp_path, always_current=True)
    model, preferences = controller.model, controller.viewer_model.preferences
    kept = preferences.plotted_experiments

    assert model.always_show_current_experiment
    assert _directories(model) == [live.directory]
    assert preferences.plotted_experiments == kept

    # The viewer shows another experiment: plotted alone too.
    model.analysis.session = other

    assert _directories(model) == [other.directory]
    assert preferences.plotted_experiments == kept


def test_unticking_plots_the_compared_set_again(tmp_path):
    controller, live, other = _plotted(tmp_path, always_current=True)
    model, preferences = controller.model, controller.viewer_model.preferences

    model.always_show_current_experiment = False

    assert _directories(model) == [other.directory, live.directory]
    assert [experiment.live for experiment in model.experiments] == [False, True]
    assert not preferences.always_show_current_experiment


def test_ticking_keeps_the_compared_set_for_later(tmp_path):
    controller, live, other = _plotted(tmp_path, always_current=False)
    model, preferences = controller.model, controller.viewer_model.preferences
    kept = preferences.plotted_experiments

    assert _directories(model) == [other.directory, live.directory]

    model.always_show_current_experiment = True

    assert _directories(model) == [live.directory]
    assert preferences.plotted_experiments == kept
    assert preferences.always_show_current_experiment


def test_import_unticks_always_current(tmp_path, monkeypatch):
    controller, live, other = _plotted(tmp_path, always_current=True)
    warnings = []
    monkeypatch.setattr(
        imported_experiments_controller,
        "_pick_directories",
        lambda default_path, title: [other.directory],
    )
    monkeypatch.setattr(
        imported_experiments_controller,
        "warning",
        lambda **kwargs: warnings.append(kwargs["message"]),
    )
    importer = ImportedExperimentsController(model=controller.model)
    model = importer.model

    model.import_experiment_button = True

    # The compared set is back, the pick among it already.
    assert not model.always_show_current_experiment
    assert _directories(model) == [other.directory, live.directory]
    assert warnings == ["yesterday is already plotted."]


def test_cancelling_the_import_leaves_always_current_ticked(tmp_path, monkeypatch):
    controller, live, _other = _plotted(tmp_path, always_current=True)
    monkeypatch.setattr(
        imported_experiments_controller,
        "_pick_directories",
        lambda default_path, title: [],
    )
    importer = ImportedExperimentsController(model=controller.model)
    model = importer.model

    model.import_experiment_button = True

    assert model.always_show_current_experiment
    assert _directories(model) == [live.directory]
