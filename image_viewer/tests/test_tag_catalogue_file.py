# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The tag catalogue's own file in the application home: loaded at start,
saved as the catalogue changes, moved there once from the preferences, and
never replaced by a stale preference after that."""

# Standard library imports.
import json
from pathlib import Path

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences
from traits.etsconfig.api import ETSConfig

# Microdrop package imports.
from device_viewer.consts import CAPTURES_DIR_NAME
from image_viewer.consts import TAG_CATALOGUE_FILENAME
from image_viewer.model import ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences
from image_viewer.tags_controller import TagsController

# Microdrop utils imports.
from microdrop_utils.json_state_file import read_json_state, write_json_state

DYE = ("dye-A", "#d73a4a")
CALIBRATION = ("calibration", "#0075ca")


@pytest.fixture
def catalogue_file(tmp_path, monkeypatch):
    """The catalogue file in a temporary application home; it does not
    exist until a test or the controller writes it."""
    home = tmp_path / "home"

    monkeypatch.setattr(ETSConfig, "application_home", str(home))

    return home / TAG_CATALOGUE_FILENAME


def _controller(root, preference_catalogue=None):
    """A tags controller on one tagless experiment, its preferences holding
    ``preference_catalogue`` as the JSON text they used to keep."""
    captures = root / "a" / CAPTURES_DIR_NAME
    captures.mkdir(parents=True)

    preferences = ImageViewerPreferences(preferences=Preferences())

    if preference_catalogue is not None:
        preferences.tag_catalogue = json.dumps(preference_catalogue)

    model = ImageViewerModel(
        preferences=preferences,
        experiments=[("a", str(captures))],
        browsed_directory=str(captures),
    )

    return TagsController(viewer_model=model)


def test_the_catalogue_loads_from_its_file(tmp_path, catalogue_file):
    write_json_state(catalogue_file, dict([DYE, CALIBRATION]))

    controller = _controller(tmp_path)

    assert controller.catalogue_path == Path(catalogue_file)
    assert controller.viewer_model.tags.catalogue == dict([DYE, CALIBRATION])


def test_loading_does_not_rewrite_the_file(tmp_path, catalogue_file):
    write_json_state(catalogue_file, dict([DYE]))
    written = catalogue_file.stat().st_mtime_ns

    _controller(tmp_path)

    assert catalogue_file.stat().st_mtime_ns == written


def test_a_catalogue_change_is_saved_at_once(tmp_path, catalogue_file):
    controller = _controller(tmp_path)
    tags = controller.viewer_model.tags

    assert not catalogue_file.exists()

    tags.catalogue = dict([DYE])

    assert read_json_state(catalogue_file) == dict([DYE])

    tags.catalogue = {}

    assert read_json_state(catalogue_file) == {}
    assert controller.viewer_model.preferences.tag_catalogue == ""


def test_the_preference_catalogue_moves_into_a_new_file(tmp_path, catalogue_file):
    controller = _controller(tmp_path, dict([DYE, (" ", "#000000")]))

    assert controller.viewer_model.tags.catalogue == dict([DYE])
    assert read_json_state(catalogue_file) == dict([DYE])
    assert controller.viewer_model.preferences.tag_catalogue == ""


def test_an_existing_file_wins_over_a_stale_preference(tmp_path, catalogue_file):
    write_json_state(catalogue_file, dict([CALIBRATION]))

    controller = _controller(tmp_path, dict([DYE]))

    assert controller.viewer_model.tags.catalogue == dict([CALIBRATION])
    assert read_json_state(catalogue_file) == dict([CALIBRATION])


def test_an_unreadable_file_still_wins_and_reads_as_empty(tmp_path, catalogue_file):
    catalogue_file.parent.mkdir(parents=True)
    catalogue_file.write_text("{not json", encoding="utf-8")

    controller = _controller(tmp_path, dict([DYE]))

    assert controller.viewer_model.tags.catalogue == {}


def test_an_unreadable_file_is_left_unchanged_by_a_new_tag(tmp_path, catalogue_file):
    catalogue_file.parent.mkdir(parents=True)
    catalogue_file.write_bytes(b"{not json")

    controller = _controller(tmp_path)

    controller.viewer_model.tags.catalogue = dict([DYE])

    assert controller.viewer_model.tags.catalogue == dict([DYE])
    assert catalogue_file.read_bytes() == b"{not json"
