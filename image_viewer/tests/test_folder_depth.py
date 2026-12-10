# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Folder depth filter: discovery walks at most ``max_depth`` folder
levels below the browsed folder, and CaptureFolderWatch never serves a
result walked to another depth."""

# Standard library imports.
import os

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from image_viewer.consts import FOLDER_DEPTH_ANY
from image_viewer.discovery import (
    NO_IMAGE_GROUP,
    UNGROUPED_BURST,
    CaptureFolderWatch,
    _walk_captures,
    discover_image_groups,
    max_folder_depth,
)
from image_viewer.model import ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences


def _make(path, mtime):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    os.utime(path, (mtime, mtime))

    return path


@pytest.fixture
def nested(tmp_path):
    """A plain folder of pictures nested 3 levels deep."""
    top = _make(tmp_path / "top.png", 1_000)
    one = _make(tmp_path / "a" / "one.png", 2_000)
    two = _make(tmp_path / "a" / "b" / "two.png", 3_000)
    three = _make(tmp_path / "a" / "b" / "c" / "three.png", 4_000)

    return tmp_path, top, one, two, three


@pytest.fixture
def experiment(tmp_path):
    """An experiment folder whose captures hold a loose image, a session's
    loose image and a session image 3 levels below the captures folder."""
    captures = tmp_path / "Experiment_1" / "captures"
    flat = _make(captures / "flat.png", 1_000)
    loose = _make(captures / "session_2" / "loose.png", 2_000)
    cy5 = _make(captures / "session_2" / "fluorescence" / "cy5" / "x.png", 3_000)

    return captures, flat, loose, cy5


def test_folder_depth_choices_map_to_walk_depths():
    assert max_folder_depth(FOLDER_DEPTH_ANY) is None
    assert max_folder_depth("0") == 0
    assert max_folder_depth("10") == 10


@pytest.mark.parametrize(
    ("max_depth", "found"),
    [(0, 1), (1, 2), (2, 3), (3, 4), (None, 4)],
)
def test_walk_keeps_images_within_the_depth(nested, max_depth, found):
    root, *images = nested

    walked, _folder_mtimes, _sessions = _walk_captures(root, max_depth=max_depth)

    assert [path for _mtime, _name, path in walked] == images[:found]


def test_walk_never_lists_folders_past_the_depth(nested):
    root, *_images = nested

    _walked, folder_mtimes, _sessions = _walk_captures(root, max_depth=1)

    assert set(folder_mtimes) == {root, root / "a"}


def test_depth_zero_groups_only_the_folders_own_images(nested):
    root, top, *_images = nested

    assert discover_image_groups(root, max_depth=0) == {
        NO_IMAGE_GROUP: [(UNGROUPED_BURST, [top])]
    }


def test_captures_depth_counts_session_levels(experiment):
    captures, flat, loose, cy5 = experiment
    shallow = {NO_IMAGE_GROUP: [(UNGROUPED_BURST, [flat]), ("session_2", [loose])]}

    # The session's subfolders lie past depth 1 and 2, yet it stays a
    # session rather than becoming an Image Group.
    assert discover_image_groups(captures, max_depth=1) == shallow
    assert discover_image_groups(captures, max_depth=2) == shallow
    assert discover_image_groups(captures, max_depth=3) == {
        **shallow,
        "fluorescence/cy5": [("session_2", [cy5])],
    }
    assert discover_image_groups(captures) == discover_image_groups(
        captures, max_depth=3
    )


def test_experiment_folder_depth_counts_from_the_experiment(experiment):
    captures, _flat, _loose, cy5 = experiment
    experiment_folder = captures.parent

    def discovered(max_depth):
        groups = discover_image_groups(experiment_folder, max_depth=max_depth)

        return {
            path
            for sessions in groups.values()
            for _, paths in sessions
            for path in paths
        }

    assert cy5 not in discovered(3)
    assert cy5 in discovered(4)
    assert cy5 in discovered(None)


@pytest.mark.parametrize("stored", ["99", "garbage"])
def test_unknown_stored_depth_falls_back_to_any(stored):
    preferences = ImageViewerPreferences(preferences=Preferences())
    preferences.folder_depth = stored

    model = ImageViewerModel(preferences=preferences)

    assert model.folder_depth == FOLDER_DEPTH_ANY

    preferences.folder_depth = "2"
    assert model.folder_depth == "2"

    preferences.folder_depth = stored
    assert model.folder_depth == FOLDER_DEPTH_ANY


def test_watch_rewalks_when_the_depth_changes(nested):
    root, top, *_images = nested
    watch = CaptureFolderWatch()

    shallow = watch.discover(root, max_depth=0)[0]
    deep = watch.discover(root, max_depth=None)[0]

    assert shallow == {NO_IMAGE_GROUP: [(UNGROUPED_BURST, [top])]}
    assert deep == discover_image_groups(root)
    assert watch.discover(root, max_depth=None)[0] is deep
    assert watch.discover(root, max_depth=0)[0] == shallow
