# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Experiment annotations: the notes sidecar, the favourites, and the one
save policy of the experiment and image notes boxes."""

# Standard library imports.
import json
import os
from pathlib import Path

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from device_viewer.consts import CAPTURES_DIR_NAME
from image_viewer import notes_controller
from image_viewer.consts import (
    EXPERIMENT_NOTES_FILENAME,
    NOTES_SAVE_DEBOUNCE_S,
    UNREADABLE_SUFFIX,
)
from image_viewer.experiment_notes import (
    favourite_experiment_names,
    read_experiment_notes,
    read_favourite,
    read_image_note,
    save_experiment_notes,
    save_favourite,
    save_image_note,
)
from image_viewer.favourites_controller import FavouritesController
from image_viewer.model import ImageViewerModel
from image_viewer.notes_controller import (
    experiment_notes_controller,
    image_notes_controller,
)
from image_viewer.preferences import ImageViewerPreferences

#: An image's path relative to its experiment folder: its note's key.
IMAGE_KEY = f"{CAPTURES_DIR_NAME}/16bit_raw/img_1.png"


def _sidecar(directory):
    return json.loads((directory / EXPERIMENT_NOTES_FILENAME).read_text("utf-8"))


# --------------------------------------------------------------------- #
# The sidecar                                                            #
# --------------------------------------------------------------------- #


def test_a_folder_without_a_sidecar_reads_as_unannotated(tmp_path):
    assert read_favourite(tmp_path) is False
    assert read_experiment_notes(tmp_path) == ""
    assert read_image_note(tmp_path, IMAGE_KEY) == ""


def test_every_annotation_round_trips_and_keeps_the_others(tmp_path):
    assert save_favourite(tmp_path, True)
    assert save_experiment_notes(tmp_path, "• drop split")
    assert save_image_note(tmp_path, IMAGE_KEY, "bubble here")
    assert save_image_note(tmp_path, "captures/img_2.png", "blurry")

    assert read_favourite(tmp_path) is True
    assert read_experiment_notes(tmp_path) == "• drop split"
    assert read_image_note(tmp_path, IMAGE_KEY) == "bubble here"
    assert read_image_note(tmp_path, "captures/img_2.png") == "blurry"

    # Changing one key leaves the rest as saved.
    assert save_favourite(tmp_path, False)
    assert save_image_note(tmp_path, IMAGE_KEY, "")

    assert _sidecar(tmp_path) == {
        "favourite": False,
        "notes": "• drop split",
        "image_notes": {"captures/img_2.png": "blurry"},
    }


def test_an_unreadable_sidecar_is_set_aside_not_overwritten(tmp_path):
    sidecar = tmp_path / EXPERIMENT_NOTES_FILENAME
    sidecar.write_text("{not json", encoding="utf-8")

    assert save_experiment_notes(tmp_path, "fresh")

    kept = tmp_path / f"{EXPERIMENT_NOTES_FILENAME}{UNREADABLE_SUFFIX}"

    assert kept.read_text(encoding="utf-8") == "{not json"
    assert _sidecar(tmp_path) == {"notes": "fresh"}


def test_an_unreadable_sidecar_that_cannot_be_moved_is_left_alone(
    tmp_path, monkeypatch
):
    sidecar = tmp_path / EXPERIMENT_NOTES_FILENAME
    sidecar.write_text("{not json", encoding="utf-8")

    def refuse(self, target):
        raise OSError("in use")

    monkeypatch.setattr(Path, "replace", refuse)

    assert not save_experiment_notes(tmp_path, "fresh")
    assert sidecar.read_text(encoding="utf-8") == "{not json"


def test_saving_puts_the_folder_modified_time_back(tmp_path):
    old = 1_700_000_000_000_000_000
    os.utime(tmp_path, ns=(old, old))

    assert save_experiment_notes(tmp_path, "notes")
    assert tmp_path.stat().st_mtime_ns == old


def test_favourite_experiment_names_reads_each_sidecar(tmp_path):
    experiments = _experiments(tmp_path, "a", "b")
    save_favourite(tmp_path / "b", True)

    assert favourite_experiment_names(experiments) == {"b"}


# --------------------------------------------------------------------- #
# The viewer model and its controllers                                   #
# --------------------------------------------------------------------- #


def _experiments(root, *names):
    """``[(name, captures folder), ...]`` for experiment folders made under
    ``root``."""
    experiments = []

    for name in names:
        captures = root / name / CAPTURES_DIR_NAME
        captures.mkdir(parents=True)
        experiments.append((name, str(captures)))

    return experiments


def _viewer_model(root, *names, **traits):
    """A viewer model showing the first of ``names``, with preferences of
    its own; ``traits`` are set once it has read them."""
    experiments = _experiments(root, *names)
    preferences = ImageViewerPreferences(preferences=Preferences())
    model = ImageViewerModel(
        preferences=preferences,
        experiments=experiments,
        browsed_directory=experiments[0][1],
    )

    model.trait_set(**traits)

    return model


def _show(model, name):
    model.browsed_directory = model.experiment_captures(name)


@pytest.fixture
def clock(monkeypatch):
    """The notes controller's monotonic clock, set by hand."""
    now = [1000.0]
    monkeypatch.setattr(notes_controller.time, "monotonic", lambda: now[0])

    return now


@pytest.fixture
def errors(monkeypatch):
    """The failure dialogs the notes controller would show."""
    shown = []
    monkeypatch.setattr(
        notes_controller, "error", lambda *args, **kwargs: shown.append(args)
    )

    return shown


def test_the_star_follows_the_favourites_and_saves_its_toggle(tmp_path):
    # Observers hold their controller weakly: keep it.
    controller = FavouritesController(viewer_model=_viewer_model(tmp_path, "a", "b"))
    model = controller.viewer_model

    assert not model.experiment_favourite

    model.favourite_button = True

    assert model.experiment_favourite
    assert model.favourite_experiments == {"a"}
    assert read_favourite(tmp_path / "a")

    _show(model, "b")

    assert not model.experiment_favourite

    _show(model, "a")
    model.favourite_button = True

    assert not model.experiment_favourite
    assert not read_favourite(tmp_path / "a")


def test_autosave_saves_once_typing_pauses(tmp_path, clock):
    model = _viewer_model(tmp_path, "a")
    controller = experiment_notes_controller(model)

    model.experiment_notes.note = "typed"
    controller.flush_notes()

    assert read_experiment_notes(tmp_path / "a") == ""

    clock[0] += NOTES_SAVE_DEBOUNCE_S
    controller.flush_notes()

    assert read_experiment_notes(tmp_path / "a") == "typed"
    assert model.experiment_notes.saved


def test_autosave_off_never_saves_while_typing(tmp_path, clock):
    model = _viewer_model(tmp_path, "a", autosave_notes=False)
    controller = experiment_notes_controller(model)

    model.experiment_notes.note = "typed"
    clock[0] += 10 * NOTES_SAVE_DEBOUNCE_S
    controller.flush_notes()

    assert read_experiment_notes(tmp_path / "a") == ""
    assert not model.experiment_notes.saved

    model.experiment_notes.save_button = True

    assert read_experiment_notes(tmp_path / "a") == "typed"


@pytest.mark.parametrize("autosave", [True, False])
def test_unsaved_experiment_notes_are_saved_on_switch_and_close(
    tmp_path, clock, autosave
):
    model = _viewer_model(tmp_path, "a", "b", autosave_notes=autosave)
    controller = experiment_notes_controller(model)

    model.experiment_notes.note = "about a"
    _show(model, "b")

    assert read_experiment_notes(tmp_path / "a") == "about a"
    assert model.experiment_notes.target == "b"
    assert model.experiment_notes.note == ""

    model.experiment_notes.note = "about b"
    controller.flush_notes(force=True)

    assert read_experiment_notes(tmp_path / "b") == "about b"


@pytest.mark.parametrize("autosave", [True, False])
def test_an_unsaved_image_note_is_saved_on_image_switch_and_close(
    tmp_path, clock, autosave
):
    model = _viewer_model(tmp_path, "a", autosave_notes=autosave)
    captures = Path(model.experiment_captures("a"))
    model.current_path = str(captures / "img_1.png")
    controller = image_notes_controller(model)

    assert model.image_notes.target == f"{CAPTURES_DIR_NAME}/img_1.png"

    model.image_notes.note = "first"
    model.current_path = str(captures / "img_2.png")

    assert read_image_note(tmp_path / "a", f"{CAPTURES_DIR_NAME}/img_1.png") == "first"
    assert model.image_notes.note == ""

    model.image_notes.note = "second"
    controller.flush_notes(force=True)

    assert read_image_note(tmp_path / "a", f"{CAPTURES_DIR_NAME}/img_2.png") == (
        "second"
    )


def test_a_failed_save_stays_unsaved_and_a_forced_flush_retries(
    tmp_path, clock, errors
):
    model = _viewer_model(tmp_path, "a", "b")
    controller = experiment_notes_controller(model)
    save = controller.save_notes
    controller.save_notes = lambda directory, target, text: False

    model.experiment_notes.note = "typed"
    clock[0] += NOTES_SAVE_DEBOUNCE_S
    controller.flush_notes()
    controller.flush_notes()

    # Reported once; the autosave waits for the next edit.
    assert len(errors) == 1
    assert not model.experiment_notes.saved

    controller.save_notes = save
    _show(model, "b")

    assert read_experiment_notes(tmp_path / "a") == "typed"
