# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The image viewer's File type filter: classifying real files by type and
PNG bit depth, JPEG 2000 reading, and narrowing the Image Groups."""

# Standard library imports.
import os
from pathlib import Path

# Third-party imports.
import cv2
import numpy as np

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from image_viewer import controller as viewer_controller_mod
from image_viewer.consts import (
    FILE_TYPE_BMP,
    FILE_TYPE_JPEG,
    FILE_TYPE_JPEG_2000,
    FILE_TYPE_PNG_8_BIT,
    FILE_TYPE_PNG_16_BIT,
    FILE_TYPE_TIFF,
)
from image_viewer.controller import ImageViewerController
from image_viewer.display import load_image_array
from image_viewer.file_types import (
    ImageFileTypeIndex,
    count_file_types,
    file_type_of,
    filter_image_groups,
)
from image_viewer.metadata import read_bits_per_channel, read_file_info
from image_viewer.model import IMAGE_GROUP_ALL, ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences

GRAY_16 = np.arange(48 * 64, dtype=np.uint16).reshape(48, 64) * 20
GRAY_8 = (np.arange(48 * 64) % 256).astype(np.uint8).reshape(48, 64)


def _write(path, array, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    assert cv2.imwrite(str(path), array)

    if mtime is not None:
        os.utime(path, (mtime, mtime))

    return path


def test_file_type_of_reads_png_bit_depth_from_the_header(tmp_path):
    colour_16 = np.dstack([GRAY_16] * 3)
    colour_8 = np.dstack([GRAY_8] * 3)
    expected = {
        _write(tmp_path / "gray16.png", GRAY_16): FILE_TYPE_PNG_16_BIT,
        _write(tmp_path / "rgb16.png", colour_16): FILE_TYPE_PNG_16_BIT,
        _write(tmp_path / "gray8.png", GRAY_8): FILE_TYPE_PNG_8_BIT,
        _write(tmp_path / "rgb8.PNG", colour_8): FILE_TYPE_PNG_8_BIT,
        _write(tmp_path / "photo.jpg", colour_8): FILE_TYPE_JPEG,
        _write(tmp_path / "photo.jpeg", colour_8): FILE_TYPE_JPEG,
        _write(tmp_path / "raw.jp2", GRAY_16): FILE_TYPE_JPEG_2000,
        _write(tmp_path / "raw.tif", GRAY_16): FILE_TYPE_TIFF,
        _write(tmp_path / "old.bmp", colour_8): FILE_TYPE_BMP,
    }

    for path, file_type in expected.items():
        assert file_type_of(path, read_bits_per_channel) == file_type, path.name


def test_file_type_index_reads_each_png_header_once(tmp_path):
    png = _write(tmp_path / "a.png", GRAY_16)
    jpeg = _write(tmp_path / "b.jpg", GRAY_8)
    reads = []

    def bits_per_channel(path):
        reads.append(path)

        return read_bits_per_channel(path)

    index = ImageFileTypeIndex(bits_per_channel=bits_per_channel)
    groups = {"None": [("ungrouped", [png, jpeg])]}

    assert index.file_types_of(groups) == {
        png: FILE_TYPE_PNG_16_BIT,
        jpeg: FILE_TYPE_JPEG,
    }

    index.file_types_of(groups)
    index.file_types_of({"None": [("ungrouped", [png])]})

    assert reads == [png]


def test_file_type_index_rereads_unreadable_and_rewritten_pngs(tmp_path):
    png = tmp_path / "a.png"
    png.write_bytes(b"not a png yet")
    reads = []

    def bits_per_channel(path):
        reads.append(path)

        return read_bits_per_channel(path)

    index = ImageFileTypeIndex(bits_per_channel=bits_per_channel)
    groups = {"None": [("ungrouped", [png])]}

    assert read_bits_per_channel(png) is None
    assert index.file_types_of(groups) == {png: FILE_TYPE_PNG_8_BIT}
    assert index.file_types_of(groups) == {png: FILE_TYPE_PNG_8_BIT}
    assert len(reads) == 2

    _write(png, GRAY_16, 2_000)

    assert index.file_types_of(groups) == {png: FILE_TYPE_PNG_16_BIT}
    assert index.file_types_of(groups) == {png: FILE_TYPE_PNG_16_BIT}
    assert len(reads) == 3

    _write(png, GRAY_8, 3_000)

    assert index.file_types_of({"None": [("ungrouped", [png])]}) == {
        png: FILE_TYPE_PNG_8_BIT
    }
    assert len(reads) == 4


def test_jpeg_2000_decodes_through_opencv_and_reports_its_header(tmp_path):
    blue = np.zeros((48, 64, 3), dtype=np.uint8)
    blue[..., 0] = 200  # OpenCV's channel order is BGR
    gray = _write(tmp_path / "gray.jp2", GRAY_16)
    colour = _write(tmp_path / "colour.jp2", blue)

    assert np.array_equal(load_image_array(gray), GRAY_16)

    rgb = load_image_array(colour)

    assert rgb.shape == (48, 64, 3) and rgb.dtype == np.uint8
    assert rgb[..., 2].mean() > 150 and rgb[..., 0].mean() < 50

    info = read_file_info(gray)

    assert info["Dimensions"] == "64 × 48 px"
    assert info["Pixel Format"] == "16-bit grayscale"
    assert read_file_info(colour)["Pixel Format"] == "24-bit RGB"


def test_filter_image_groups_drops_emptied_sessions_and_groups():
    raw_a, raw_b, display_a = Path("a/raw.png"), Path("b/raw.png"), Path("a/d.jpg")
    unknown = Path("a/other.xyz")
    groups = {
        "16bit_raw": [("a", [raw_a]), ("b", [raw_b])],
        "display": [("a", [display_a, unknown])],
    }
    file_types = {
        raw_a: FILE_TYPE_PNG_16_BIT,
        raw_b: FILE_TYPE_PNG_16_BIT,
        display_a: FILE_TYPE_JPEG,
    }

    assert filter_image_groups(groups, file_types, []) is groups
    assert filter_image_groups(groups, file_types, [FILE_TYPE_PNG_16_BIT]) == {
        "display": [("a", [display_a, unknown])]
    }
    assert filter_image_groups(groups, file_types, [FILE_TYPE_JPEG]) == {
        "16bit_raw": [("a", [raw_a]), ("b", [raw_b])],
        "display": [("a", [unknown])],
    }
    assert count_file_types(file_types) == {
        FILE_TYPE_PNG_16_BIT: 2,
        FILE_TYPE_JPEG: 1,
    }


def _viewer(monkeypatch, tmp_path):
    """Model + controller over one session holding a 16-bit raw group and
    an 8-bit display group, on preferences of its own."""
    captures = tmp_path / "captures"
    session = captures / "Run_a"
    paths = {
        "raw_1": _write(session / "16bit_raw" / "raw_1.png", GRAY_16, 1_000),
        "raw_2": _write(session / "16bit_raw" / "raw_2.png", GRAY_16, 1_100),
        "display": _write(session / "display" / "display_1.png", GRAY_8, 1_050),
    }
    controller, model = _viewer_over(monkeypatch, captures)

    return controller, model, paths


def _viewer_over(monkeypatch, captures):
    """Model + controller browsing ``captures``, on preferences of their
    own."""
    monkeypatch.setattr(
        viewer_controller_mod,
        "load_image_array",
        lambda path: np.zeros((2, 2), dtype=np.uint16),
    )
    preferences = ImageViewerPreferences(preferences=Preferences())
    model = ImageViewerModel(preferences=preferences)
    controller = ImageViewerController(model=model)
    monkeypatch.setattr(controller, "_scan_directory", lambda: captures)
    controller.rescan()

    return controller, model


def test_unticking_a_type_hides_its_group_and_moves_off_its_image(
    monkeypatch, tmp_path
):
    _controller, model, paths = _viewer(monkeypatch, tmp_path)

    assert model.subdirectory_names == [IMAGE_GROUP_ALL, "16bit_raw", "display"]
    assert model.file_type_choices == [
        (FILE_TYPE_PNG_16_BIT, "PNG 16-bit (2)"),
        (FILE_TYPE_PNG_8_BIT, "PNG 8-bit (1)"),
    ]
    assert model.shown_file_types == [FILE_TYPE_PNG_16_BIT, FILE_TYPE_PNG_8_BIT]

    model.selected_subdirectory = "16bit_raw"
    model.current_path = str(paths["raw_2"])
    model.shown_file_types = [FILE_TYPE_PNG_8_BIT]

    assert model.hidden_file_types == [FILE_TYPE_PNG_16_BIT]
    assert model.preferences.hidden_file_types == [FILE_TYPE_PNG_16_BIT]
    assert model.subdirectory_names == [IMAGE_GROUP_ALL, "display"]
    assert model.selected_subdirectory == IMAGE_GROUP_ALL
    assert model.paths == [paths["display"]]
    assert model.current_path == str(paths["display"])
    assert model.experiment_filters_title == "Filter by (1 active)"
    # The counts are the experiment's, whatever is ticked.
    assert model.file_type_choices[0] == (FILE_TYPE_PNG_16_BIT, "PNG 16-bit (2)")

    model.shown_file_types = [FILE_TYPE_PNG_16_BIT, FILE_TYPE_PNG_8_BIT]

    assert model.hidden_file_types == []
    assert model.subdirectory_names == [IMAGE_GROUP_ALL, "16bit_raw", "display"]
    assert model.current_path == str(paths["display"])


def test_a_hidden_type_absent_from_the_experiment_stays_hidden(monkeypatch, tmp_path):
    _controller, model, _paths = _viewer(monkeypatch, tmp_path)
    model.hidden_file_types = [FILE_TYPE_JPEG]

    assert model.shown_file_types == [FILE_TYPE_PNG_16_BIT, FILE_TYPE_PNG_8_BIT]
    assert model.experiment_filters_title == "Filter by"

    model.shown_file_types = [FILE_TYPE_PNG_8_BIT]

    assert model.hidden_file_types == [FILE_TYPE_PNG_16_BIT, FILE_TYPE_JPEG]


def test_showing_an_image_of_a_hidden_type_ticks_it(monkeypatch, tmp_path):
    controller, model, paths = _viewer(monkeypatch, tmp_path)
    model.shown_file_types = [FILE_TYPE_PNG_8_BIT]

    controller.show_image(paths["raw_1"])

    assert model.hidden_file_types == []
    assert model.current_path == str(paths["raw_1"])
    assert paths["raw_1"] in model.paths


def test_showing_an_undiscovered_capture_of_a_hidden_type_ticks_it(
    monkeypatch, tmp_path
):
    controller, model, paths = _viewer(monkeypatch, tmp_path)
    model.shown_file_types = [FILE_TYPE_PNG_8_BIT]
    fresh = _write(paths["raw_1"].parent / "raw_3.png", GRAY_16)

    assert fresh not in model.file_types

    controller.show_image(fresh)

    assert model.hidden_file_types == []
    assert model.current_path == str(fresh)


def test_narrowing_the_sessions_keeps_the_session_slider_on_the_selected_one(
    monkeypatch, tmp_path
):
    captures = tmp_path / "captures"
    colour_8 = np.dstack([GRAY_8] * 3)
    _write(captures / "Run_a" / "frames" / "frame.jpg", colour_8, 1_000)
    _write(captures / "Run_b" / "frames" / "frame.png", GRAY_16, 1_100)
    _write(captures / "Run_c" / "frames" / "frame.png", GRAY_16, 1_200)
    _controller, model = _viewer_over(monkeypatch, captures)

    model.selected_burst = "Run_c"

    assert model.burst_names[1:] == ["Run_a", "Run_b", "Run_c"]
    assert model.burst_index == 3

    model.shown_file_types = [FILE_TYPE_PNG_16_BIT]

    assert model.burst_names[1:] == ["Run_b", "Run_c"]
    assert model.selected_burst == "Run_c"
    assert model.burst_index == 2
