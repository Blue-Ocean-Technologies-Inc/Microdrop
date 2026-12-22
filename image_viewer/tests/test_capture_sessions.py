# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Capture Sessions apply only to a MicroDrop experiment's captures: any
other folder of pictures is browsed by its subfolders alone."""

# Standard library imports.
import os

# Third-party imports.
import numpy as np

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from image_viewer import controller as viewer_controller_mod
from image_viewer.controller import ImageViewerController
from image_viewer.discovery import (
    EXPERIMENT_FOLDER_GROUP,
    NO_IMAGE_GROUP,
    UNGROUPED_BURST,
    capture_sessions_root,
    discover_image_groups,
)
from image_viewer.model import BURST_FILTER_ALL, IMAGE_GROUP_ALL, ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences


def _make(path, mtime):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    os.utime(path, (mtime, mtime))

    return path


def _photos(root):
    """A personal photo folder: years, then trips, nested."""
    return {
        "beach": _make(root / "2024" / "trip" / "beach.jpg", 1_000),
        "hike": _make(root / "2024" / "trip" / "hike.jpg", 2_000),
        "party": _make(root / "2025" / "party.png", 3_000),
        "loose": _make(root / "loose.png", 500),
    }


def test_a_custom_folder_groups_by_relative_path_without_sessions(tmp_path):
    photos = _photos(tmp_path / "Photos")

    groups = discover_image_groups(tmp_path / "Photos")

    assert capture_sessions_root(tmp_path / "Photos") is None
    assert groups == {
        "2024/trip": [(UNGROUPED_BURST, [photos["beach"], photos["hike"]])],
        "2025": [(UNGROUPED_BURST, [photos["party"]])],
        NO_IMAGE_GROUP: [(UNGROUPED_BURST, [photos["loose"]])],
    }


def test_an_experiment_captures_folder_keeps_its_sessions(tmp_path):
    captures = tmp_path / "experiment" / "captures"
    raw = _make(captures / "Mix_1" / "16bit_raw" / "a_raw.png", 1_000)
    display = _make(captures / "Mix_1" / "a.png", 1_100)
    legacy = _make(captures / "16bit_raw" / "old_raw.png", 500)

    groups = discover_image_groups(captures)

    assert capture_sessions_root(captures) == captures
    assert groups == {
        "16bit_raw": [(UNGROUPED_BURST, [legacy]), ("Mix_1", [raw])],
        NO_IMAGE_GROUP: [("Mix_1", [display])],
    }


def test_an_experiment_folder_takes_its_sessions_from_its_captures(tmp_path):
    experiment = tmp_path / "experiment"
    raw = _make(experiment / "captures" / "Mix_1" / "16bit_raw" / "a_raw.png", 1_000)
    plot = _make(experiment / "logs" / "plot.png", 2_000)

    groups = discover_image_groups(experiment)

    assert capture_sessions_root(experiment) == experiment / "captures"
    assert groups == {
        "16bit_raw": [("Mix_1", [raw])],
        "./logs": [(UNGROUPED_BURST, [plot])],
    }


def test_an_experiment_folder_keeps_its_own_folders_out_of_the_sessions(tmp_path):
    experiment = tmp_path / "experiment"
    captures = experiment / "captures"
    raw = _make(captures / "Mix_1" / "16bit_raw" / "a_raw.png", 1_000)
    captured_log = _make(captures / "logs" / "b.png", 1_100)
    captured_loose = _make(captures / "c.png", 1_200)
    plot = _make(experiment / "Mix_1" / "plot.png", 2_000)
    log = _make(experiment / "logs" / "a.png", 2_100)
    loose = _make(experiment / "loose.png", 2_200)

    groups = discover_image_groups(experiment)

    assert groups == {
        "16bit_raw": [("Mix_1", [raw])],
        "logs": [(UNGROUPED_BURST, [captured_log])],
        NO_IMAGE_GROUP: [(UNGROUPED_BURST, [captured_loose])],
        "./Mix_1": [(UNGROUPED_BURST, [plot])],
        "./logs": [(UNGROUPED_BURST, [log])],
        EXPERIMENT_FOLDER_GROUP: [(UNGROUPED_BURST, [loose])],
    }


def test_a_differently_cased_captures_folder_is_no_experiment(tmp_path):
    videos = tmp_path / "Videos"
    clip = _make(videos / "Captures" / "Game" / "16bit_raw" / "clip.png", 1_000)

    assert capture_sessions_root(videos) is None
    assert capture_sessions_root(videos / "Captures") is None
    assert discover_image_groups(videos) == {
        "Captures/Game/16bit_raw": [(UNGROUPED_BURST, [clip])],
    }


def _viewer_over(monkeypatch, folder):
    """Model + controller browsing ``folder``, image loading stubbed out,
    on preferences of their own."""
    monkeypatch.setattr(
        viewer_controller_mod,
        "load_image_array",
        lambda path: np.zeros((2, 2), dtype=np.uint16),
    )
    preferences = ImageViewerPreferences(preferences=Preferences())
    model = ImageViewerModel(preferences=preferences)
    controller = ImageViewerController(model=model)
    monkeypatch.setattr(controller, "_scan_directory", lambda: folder)
    controller.rescan()

    return controller, model


def test_browsing_a_custom_folder_hides_the_sessions(monkeypatch, tmp_path):
    photos = _photos(tmp_path / "Photos")

    _controller, model = _viewer_over(monkeypatch, tmp_path / "Photos")

    assert not model.has_capture_sessions
    assert model.subdirectory_names == [
        IMAGE_GROUP_ALL,
        NO_IMAGE_GROUP,
        "2024/trip",
        "2025",
    ]
    assert model.burst_names == [BURST_FILTER_ALL, UNGROUPED_BURST]
    assert model.session_of(photos["hike"]) == UNGROUPED_BURST

    model.selected_subdirectory = "2024/trip"

    assert model.paths == [photos["beach"], photos["hike"]]


def test_browsing_experiment_captures_shows_the_sessions(monkeypatch, tmp_path):
    captures = tmp_path / "experiment" / "captures"
    raw = _make(captures / "Mix_1" / "16bit_raw" / "a_raw.png", 1_000)
    _make(captures / "Rinse_2" / "16bit_raw" / "b_raw.png", 2_000)

    _controller, model = _viewer_over(monkeypatch, captures)

    assert model.has_capture_sessions
    assert model.burst_names == [BURST_FILTER_ALL, "Mix_1", "Rinse_2"]
    assert model.session_of(raw) == "Mix_1"


def test_switching_from_an_experiment_to_a_custom_folder(monkeypatch, tmp_path):
    experiment = tmp_path / "experiment"
    raw = _make(experiment / "captures" / "Mix_1" / "16bit_raw" / "a_raw.png", 1_000)
    photos = _photos(tmp_path / "Photos")
    controller, model = _viewer_over(monkeypatch, experiment)

    model.selected_subdirectory = "16bit_raw"
    model.selected_burst = "Mix_1"

    assert model.has_capture_sessions
    assert model.current_path == str(raw)

    monkeypatch.setattr(controller, "_scan_directory", lambda: tmp_path / "Photos")
    controller.rescan()

    assert not model.has_capture_sessions
    assert model.selected_subdirectory in model.subdirectory_names
    assert model.selected_burst in model.burst_names
    assert model.current_path in [str(path) for path in photos.values()]
