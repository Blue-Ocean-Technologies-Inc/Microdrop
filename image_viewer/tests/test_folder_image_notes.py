# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Image notes in a browsed folder outside every experiment: kept in that
folder's own sidecar, image notes only; an experiment's images keep
theirs in the experiment's sidecar as before, even browsed from above."""

# Standard library imports.
import json
import os

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from device_viewer.consts import CAPTURES_DIR_NAME
from image_viewer import experiment_notes, notes_controller
from image_viewer.consts import EXPERIMENT_NOTES_FILENAME
from image_viewer.experiment_notes import read_image_note
from image_viewer.model import ImageViewerModel
from image_viewer.notes_controller import (
    experiment_notes_controller,
    image_notes_controller,
)
from image_viewer.preferences import ImageViewerPreferences


def _sidecar(directory):
    return json.loads((directory / EXPERIMENT_NOTES_FILENAME).read_text("utf-8"))


def _viewer_model(browsed, experiments=()):
    """A viewer model browsing ``browsed`` among ``experiments``."""
    preferences = ImageViewerPreferences(preferences=Preferences())

    return ImageViewerModel(
        preferences=preferences,
        experiments=list(experiments),
        browsed_directory=str(browsed),
    )


@pytest.fixture
def errors(monkeypatch):
    """The failure dialogs the notes controller would show."""
    shown = []
    monkeypatch.setattr(
        notes_controller, "error", lambda *args, **kwargs: shown.append(args)
    )

    return shown


def test_a_custom_folder_keeps_image_notes_in_its_own_sidecar(tmp_path):
    browsed = tmp_path / "Downloads"
    (browsed / "sub").mkdir(parents=True)
    old = 1_700_000_000_000_000_000
    os.utime(browsed, ns=(old, old))

    model = _viewer_model(browsed)
    model.current_path = str(browsed / "sub" / "img.png")

    # Observers hold their controller weakly: keep both.
    image_controller = image_notes_controller(model)
    experiment_controller = experiment_notes_controller(model)

    assert model.displayed_experiment == ""
    assert model.image_notes.target == "sub/img.png"
    assert model.experiment_notes.target == ""

    model.image_notes.note = "bubble"
    image_controller.flush_notes(force=True)
    experiment_controller.flush_notes(force=True)

    # Image notes only, and the folder's time put back so the capture
    # watch sees no change.
    assert _sidecar(browsed) == {"image_notes": {"sub/img.png": "bubble"}}
    assert browsed.stat().st_mtime_ns == old

    model.current_path = str(browsed / "other.png")

    assert model.image_notes.note == ""

    model.current_path = str(browsed / "sub" / "img.png")

    assert model.image_notes.note == "bubble"
    assert model.image_notes.saved


def test_an_experiment_subfolder_still_uses_the_experiments_sidecar(tmp_path):
    captures = tmp_path / "exp" / CAPTURES_DIR_NAME
    browsed = captures / "16bit_raw"
    browsed.mkdir(parents=True)

    model = _viewer_model(browsed, [("exp", str(captures))])
    model.current_path = str(browsed / "img.png")
    controller = image_notes_controller(model)

    assert model.displayed_experiment == "exp"

    model.image_notes.note = "split"
    controller.flush_notes(force=True)

    key = f"{CAPTURES_DIR_NAME}/16bit_raw/img.png"

    assert read_image_note(tmp_path / "exp", key) == "split"
    assert not (browsed / EXPERIMENT_NOTES_FILENAME).exists()


def test_a_folder_above_experiments_keeps_their_notes_in_their_sidecars(tmp_path):
    experiment = tmp_path / "exp"
    captures = experiment / CAPTURES_DIR_NAME
    (captures / "sub").mkdir(parents=True)

    # Browsing the Experiments root itself: no experiment is displayed.
    model = _viewer_model(tmp_path, [("exp", str(captures))])
    model.current_path = str(captures / "sub" / "img.png")
    controller = image_notes_controller(model)

    assert model.displayed_experiment == ""

    key = f"{CAPTURES_DIR_NAME}/sub/img.png"

    assert model.image_notes.target == key

    model.image_notes.note = "inside"
    controller.flush_notes(force=True)

    # A loose image beside the experiments keeps the root's sidecar.
    model.current_path = str(tmp_path / "loose.png")
    model.image_notes.note = "outside"
    controller.flush_notes(force=True)

    assert read_image_note(experiment, key) == "inside"
    assert _sidecar(tmp_path) == {"image_notes": {"loose.png": "outside"}}

    # Browsing the experiment finds the same note under the same key.
    model.browsed_directory = str(captures)
    model.current_path = str(captures / "sub" / "img.png")

    assert model.displayed_experiment == "exp"
    assert model.image_notes.target == key
    assert model.image_notes.note == "inside"


def test_a_failed_save_in_a_custom_folder_reports_and_keeps_the_draft(
    tmp_path, monkeypatch, errors
):
    model = _viewer_model(tmp_path)
    model.current_path = str(tmp_path / "img.png")
    controller = image_notes_controller(model)

    # A read-only folder: the write itself fails.
    monkeypatch.setattr(experiment_notes, "write_json_state", lambda *args: False)

    model.image_notes.note = "draft"
    controller.flush_notes(force=True)
    controller.flush_notes(force=True)

    assert len(errors) == 1
    assert model.image_notes.note == "draft"
    assert not model.image_notes.saved


def test_a_plain_folder_below_one_named_captures_keeps_its_own_sidecar(tmp_path):
    browsed = tmp_path / CAPTURES_DIR_NAME / "run1"
    browsed.mkdir(parents=True)

    model = _viewer_model(browsed)
    model.current_path = str(browsed / "img.png")
    controller = image_notes_controller(model)

    assert model.image_notes.target == "img.png"

    model.image_notes.note = "plain"
    controller.flush_notes(force=True)

    assert _sidecar(browsed) == {"image_notes": {"img.png": "plain"}}
    assert not (tmp_path / EXPERIMENT_NOTES_FILENAME).exists()
