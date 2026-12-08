# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Experiment tags: the sidecar's tags, the catalogue, the tags controller's
saves and Manage Tags changes, and the text colour a tag reads in."""

# Standard library imports.
import json
import os
from pathlib import Path

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences
from traits.etsconfig.api import ETSConfig

# Microdrop package imports.
from device_viewer.consts import CAPTURES_DIR_NAME
from image_viewer import tags_controller
from image_viewer.consts import (
    EXPERIMENT_NOTES_FILENAME,
    TAG_CATALOGUE_FILENAME,
    TAG_FALLBACK_COLOR,
)
from image_viewer.experiment_notes import (
    read_experiment_notes,
    read_experiment_tags,
    read_favourite,
    save_experiment_notes,
    save_experiment_tags,
    save_favourite,
)
from image_viewer.experiment_tags import (
    parse_catalogue,
    parse_tags,
    readable_text_color,
    replace_tag,
)
from image_viewer.model import ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences
from image_viewer.tags_controller import TagsController
from image_viewer.tags_model import NewTag, TagManager
from microdrop_application.dialogs.pyface_wrapper import CANCEL, NO, YES

# Microdrop utils imports.
from microdrop_utils.color_helpers import hex_to_rgb
from microdrop_utils.json_state_file import read_json_state, write_json_state

DYE = ("dye-A", "#d73a4a")
CALIBRATION = ("calibration", "#0075ca")


def _sidecar(directory):
    return json.loads((directory / EXPERIMENT_NOTES_FILENAME).read_text("utf-8"))


@pytest.fixture(autouse=True)
def application_home(tmp_path, monkeypatch):
    """Keep the catalogue file out of the user's real application home."""
    home = tmp_path / "home"

    monkeypatch.setattr(ETSConfig, "application_home", str(home))

    return home


def _catalogue_file():
    return Path(ETSConfig.application_home) / TAG_CATALOGUE_FILENAME


def _controller(root, tags_by_experiment, catalogue=None):
    """A tags controller on a viewer model showing the first experiment of
    ``tags_by_experiment`` (``{name: tags saved in its sidecar}``)."""
    experiments = []

    for name, tags in tags_by_experiment.items():
        captures = root / name / CAPTURES_DIR_NAME
        captures.mkdir(parents=True)
        experiments.append((name, str(captures)))

        if tags:
            save_experiment_tags(root / name, tags)

    if catalogue:
        write_json_state(_catalogue_file(), catalogue)

    preferences = ImageViewerPreferences(preferences=Preferences())
    model = ImageViewerModel(
        preferences=preferences,
        experiments=experiments,
        browsed_directory=experiments[0][1],
    )

    return TagsController(viewer_model=model)


@pytest.fixture
def answers(monkeypatch):
    """The answers the tags controller's confirm dialog gives, in turn, and
    the error dialogs it shows."""
    queued = []
    errors = []

    monkeypatch.setattr(tags_controller, "confirm", lambda *a, **k: queued.pop(0))
    monkeypatch.setattr(tags_controller, "error", lambda *a, **k: errors.append(a))

    return queued, errors


# --------------------------------------------------------------------- #
# The sidecar and the tag data                                           #
# --------------------------------------------------------------------- #


def test_tags_round_trip_and_keep_the_other_annotations(tmp_path):
    assert save_favourite(tmp_path, True)
    assert save_experiment_notes(tmp_path, "drop split")
    assert save_experiment_tags(tmp_path, [DYE, CALIBRATION])

    assert read_experiment_tags(tmp_path) == [DYE, CALIBRATION]
    assert read_favourite(tmp_path) is True
    assert read_experiment_notes(tmp_path) == "drop split"
    assert _sidecar(tmp_path) == {
        "favourite": True,
        "notes": "drop split",
        "tags": [
            {"name": "dye-A", "color": "#d73a4a"},
            {"name": "calibration", "color": "#0075ca"},
        ],
    }


def test_saving_tags_puts_the_folder_modified_time_back(tmp_path):
    old = 1_700_000_000_000_000_000
    os.utime(tmp_path, ns=(old, old))

    assert save_experiment_tags(tmp_path, [DYE])
    assert tmp_path.stat().st_mtime_ns == old


def test_malformed_tags_are_skipped_or_repaired():
    value = [
        {"name": " dye-A ", "color": "#D73A4A"},
        {"name": "dye-A", "color": "#000000"},
        {"name": "", "color": "#000000"},
        {"color": "#000000"},
        "calibration",
        {"name": "odd", "color": "red"},
    ]

    assert parse_tags(value) == [DYE, ("odd", TAG_FALLBACK_COLOR)]
    assert parse_tags({"name": "dye-A"}) == []


def test_the_catalogue_round_trips_and_ignores_unreadable_text():
    catalogue = dict([DYE, CALIBRATION])

    assert parse_catalogue(catalogue) == catalogue
    assert parse_catalogue(json.dumps(catalogue)) == catalogue
    assert parse_catalogue("{not json") == {}
    assert parse_catalogue("[]") == {}


def test_replace_tag_renames_in_place_without_repeating_a_name():
    tags = [DYE, CALIBRATION, ("blank", "#ffffff")]

    assert replace_tag(tags, "dye-A", ("dye-B", "#000000")) == [
        ("dye-B", "#000000"),
        CALIBRATION,
        ("blank", "#ffffff"),
    ]
    assert replace_tag(tags, "dye-A", ("blank", "#000000")) == [
        ("blank", "#000000"),
        CALIBRATION,
    ]
    assert replace_tag(tags, "calibration") == [DYE, ("blank", "#ffffff")]


@pytest.mark.parametrize(
    "color, expected",
    [
        ("#ffffff", "#000000"),
        ("#000000", "#ffffff"),
        ("#fbca04", "#000000"),
        ("#a2eeef", "#000000"),
        ("#0075ca", "#ffffff"),
        ("#7057ff", "#ffffff"),
        ("not a colour", "#000000"),
    ],
)
def test_readable_text_color(color, expected):
    assert readable_text_color(color) == expected


def test_a_new_tag_of_a_catalogue_name_keeps_the_catalogue_colour():
    form = NewTag(catalogue=dict([DYE]), name=" dye-A ", color=hex_to_rgb("#000000"))

    assert form.tag == DYE
    assert form.hint

    form.name = "fresh"

    assert form.tag == ("fresh", "#000000")
    assert not form.hint
    assert NewTag(name=" ").tag is None


# --------------------------------------------------------------------- #
# The tags controller                                                    #
# --------------------------------------------------------------------- #


def test_the_catalogue_absorbs_sidecar_tags_without_recolouring_them(tmp_path):
    controller = _controller(
        tmp_path,
        {
            "a": [("dye-A", "#111111")],
            "b": [("dye-A", "#222222"), CALIBRATION],
            "c": [],
        },
        catalogue={"calibration": "#333333"},
    )
    model = controller.viewer_model
    tags = model.tags

    # First colour seen wins; a catalogue tag keeps its colour.
    assert tags.catalogue == {"dye-A": "#111111", "calibration": "#333333"}
    assert tags.experiment_tags == {
        "a": [("dye-A", "#111111")],
        "b": [("dye-A", "#222222"), CALIBRATION],
        "c": [],
    }
    assert read_experiment_tags(tmp_path / "b") == [("dye-A", "#222222"), CALIBRATION]
    assert read_json_state(_catalogue_file()) == tags.catalogue
    assert model.preferences.tag_catalogue == ""
    assert model.experiment_choices["b"] == "b · dye-A, calibration"


def test_editing_the_chips_saves_the_displayed_experiment(tmp_path, answers):
    controller = _controller(tmp_path, {"a": [], "b": [DYE]})
    model = controller.viewer_model

    model.displayed_tags = [CALIBRATION]

    assert read_experiment_tags(tmp_path / "a") == [CALIBRATION]
    assert model.displayed_tags == [CALIBRATION]
    assert model.tags.catalogue == dict([DYE, CALIBRATION])

    model.browsed_directory = model.experiment_captures("b")

    assert model.displayed_tags == [DYE]


def test_rename_and_recolour_rewrite_every_experiment_carrying_the_tag(
    tmp_path, answers
):
    controller = _controller(
        tmp_path, {"a": [DYE, CALIBRATION], "b": [("dye-A", "#222222")], "c": []}
    )
    tags = controller.viewer_model.tags
    old = 1_700_000_000_000_000_000
    os.utime(tmp_path / "b", ns=(old, old))
    tags.tag_filter = ["dye-A"]
    controller._manager = manager = TagManager(tags=tags, selected_tag="dye-A")

    assert manager.color == hex_to_rgb(DYE[1])

    manager.trait_set(name="dye-B", color=hex_to_rgb("#000000"))
    manager.apply_button = True

    renamed = ("dye-B", "#000000")

    assert read_experiment_tags(tmp_path / "a") == [renamed, CALIBRATION]
    assert read_experiment_tags(tmp_path / "b") == [renamed]
    assert not (tmp_path / "c" / EXPERIMENT_NOTES_FILENAME).exists()
    assert (tmp_path / "b").stat().st_mtime_ns == old
    assert tags.experiment_tags["b"] == [renamed]
    assert tags.catalogue == dict([renamed, CALIBRATION])
    assert tags.tag_filter == ["dye-B"]
    assert manager.selected_tag == "dye-B"

    # Only the catalogue: the experiments keep their colour.
    manager.trait_set(color=hex_to_rgb("#ffffff"), apply_to_experiments=False)
    manager.apply_button = True

    assert tags.catalogue["dye-B"] == "#ffffff"
    assert read_experiment_tags(tmp_path / "b") == [renamed]

    # The experiments keep the old name, so the filter does too.
    manager.name = "dye-C"
    manager.apply_button = True

    assert "dye-C" in tags.catalogue
    assert read_experiment_tags(tmp_path / "b") == [renamed]
    assert tags.tag_filter == ["dye-B"]

    # Never onto another tag's name.
    manager.name = "calibration"
    manager.apply_button = True

    assert len(answers[1]) == 1
    assert read_experiment_tags(tmp_path / "a") == [renamed, CALIBRATION]


@pytest.mark.parametrize("remove_from_experiments", [True, False])
def test_deleting_a_tag_asks_before_touching_the_experiments(
    tmp_path, answers, remove_from_experiments
):
    controller = _controller(tmp_path, {"a": [DYE, CALIBRATION], "b": [DYE]})
    tags = controller.viewer_model.tags
    tags.tag_filter = ["dye-A"]
    controller._manager = manager = TagManager(tags=tags, selected_tag="dye-A")
    answers[0].append(YES if remove_from_experiments else NO)

    manager.delete_button = True

    assert tags.catalogue == dict([CALIBRATION])
    assert tags.tag_filter == []
    assert manager.selected_tag == "calibration"

    if remove_from_experiments:
        assert read_experiment_tags(tmp_path / "a") == [CALIBRATION]
        assert read_experiment_tags(tmp_path / "b") == []
    else:
        assert read_experiment_tags(tmp_path / "a") == [DYE, CALIBRATION]
        assert tags.experiment_tags["b"] == [DYE]


def test_cancelling_a_delete_changes_nothing(tmp_path, answers):
    controller = _controller(tmp_path, {"a": [DYE]})
    tags = controller.viewer_model.tags
    controller._manager = manager = TagManager(tags=tags, selected_tag="dye-A")
    answers[0].append(CANCEL)

    manager.delete_button = True

    assert tags.catalogue == dict([DYE])
    assert read_experiment_tags(tmp_path / "a") == [DYE]
