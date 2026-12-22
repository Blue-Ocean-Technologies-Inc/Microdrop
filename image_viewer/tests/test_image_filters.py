# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Image name and embedded-metadata filters in the image viewer: query
matching, per-file-version metadata caching, composition with File type
and Folder depth, selection/navigation preservation, refresh, and clearing."""

# Standard library imports.
import json
import os
from pathlib import Path
from types import SimpleNamespace

# Third-party imports.
import numpy as np
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences
from pyface.qt.QtGui import QImage

# Microdrop package imports.
from image_viewer import controller as viewer_controller_mod
from image_viewer.consts import FILE_TYPE_PNG_8_BIT, FILE_TYPE_PNG_16_BIT
from image_viewer.controller import ImageViewerController
from image_viewer.image_filters import (
    extract_metadata_entries,
    matches_metadata_filter,
    matches_name_filter,
    parse_metadata_query,
)
from image_viewer.image_metadata_index import ImageMetadataIndex
from image_viewer.metadata import read_png_text
from image_viewer.model import IMAGE_FILTER_ALL, IMAGE_GROUP_ALL, ImageViewerModel
from image_viewer.preferences import ImageViewerPreferences


def _write_png(path, texts=None, mtime=None, bits=16):
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = QImage.Format_Grayscale16 if bits == 16 else QImage.Format_Grayscale8
    image = QImage(8, 6, fmt)
    image.fill(100)

    for key, value in (texts or {}).items():
        image.setText(key, value)

    assert image.save(str(path))

    if mtime is not None:
        os.utime(path, (mtime, mtime))

    return path


def _write_jpg(path, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(8, 6, QImage.Format_RGB32)
    image.fill(100)

    assert image.save(str(path), "JPG")

    if mtime is not None:
        os.utime(path, (mtime, mtime))

    return path


def _viewer_over(monkeypatch, captures):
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


@pytest.mark.parametrize(
    ("name", "query", "expected"),
    [
        ("2026_10_29-fam_01.png", "", True),
        ("2026_10_29-fam_01.png", "FAM 01", True),
        ("2026_10_29-fam_01.png", "2026_10_29*", True),
        ("2026_10_29-fam_01.png", "*fam*.png", True),
        ("2026_10_29-fam_01.png", r"/-(fam|cy5)_\d+/", True),
        ("2026_10_29-fam_01.png", "cy5", False),
        ("run(1).png", "/run(1/", True),
    ],
)
def test_matches_name_filter(name, query, expected):
    assert matches_name_filter(name, query) is expected


def test_extract_metadata_entries_skips_descriptions_and_flattens_nested_dicts():
    texts = {
        "CaptureDetails": json.dumps(
            {
                "exposure_us": 50000,
                "filter": "FAM",
                "led_intensities": {"blue": 40, "green": 0},
                "version": "1.0.0",
                "field_descriptions": {"exposure_us": "Camera shutter time"},
            }
        ),
        "Note": "spot 3",
    }

    entries = extract_metadata_entries(texts)

    assert matches_metadata_filter(entries, "FAM") is True
    assert matches_metadata_filter(entries, "filter:fam") is True
    assert matches_metadata_filter(entries, "exposure:50000") is True
    assert matches_metadata_filter(entries, "CaptureDetails.filter:FAM") is True
    assert matches_metadata_filter(entries, "led_intensities.blue:40") is True
    assert matches_metadata_filter(entries, "blue:40") is True
    assert matches_metadata_filter(entries, "blue:0") is False
    assert matches_metadata_filter(entries, "version:1.0.0") is True
    assert matches_metadata_filter(entries, 'note:"spot 3"') is True
    assert matches_metadata_filter(entries, '"spot 3"') is True
    assert matches_metadata_filter(entries, "filter:/fam|cy5/") is True
    assert matches_metadata_filter(entries, "exposure:") is True
    assert matches_metadata_filter(entries, "missing_key:") is False
    assert matches_metadata_filter(entries, "shutter") is False


def test_extract_metadata_entries_handles_invalid_and_deeply_nested_json_per_chunk():
    deeply_nested = '{"a":' * 1500 + '"leaf"' + "}" * 1500
    moderately_deep = '{"k":' * 40 + '"deep_leaf"' + "}" * 40
    texts = {
        "Broken": "{not valid json",
        "TooDeep": deeply_nested,
        "Capped": moderately_deep,
        "CaptureDetails": json.dumps({"filter": "FAM", "gain": 12}),
    }

    entries = extract_metadata_entries(texts)

    assert matches_metadata_filter(entries, "filter:FAM") is True
    assert matches_metadata_filter(entries, "gain:12") is True
    assert matches_metadata_filter(entries, 'Broken:"not valid"') is True
    assert matches_metadata_filter(entries, "TooDeep:leaf") is True
    assert matches_metadata_filter(entries, "Capped.k:deep_leaf") is True


def test_parse_metadata_query_keeps_timestamps_as_plain_text():
    assert parse_metadata_query("14:03:27") == [("text", "14:03:27", False)]
    assert parse_metadata_query("timestamp_utc:2026-10-15T14:03:27") == [
        ("kv", "timestamp_utc", "2026-10-15T14:03:27", False)
    ]


def test_empty_metadata_matches_only_empty_query():
    assert matches_metadata_filter((), "") is True
    assert matches_metadata_filter((), "   ") is True
    assert matches_metadata_filter((), "FAM") is False
    assert matches_metadata_filter((), "filter:FAM") is False


def test_metadata_index_reads_each_png_once_and_rereads_rewritten_file(tmp_path):
    png = _write_png(
        tmp_path / "a.png",
        {"CaptureDetails": json.dumps({"filter": "FAM"})},
        mtime=1_000,
    )
    jpg = _write_jpg(tmp_path / "b.jpg", mtime=1_000)
    jp2 = tmp_path / "c.jp2"
    jp2.write_bytes(b"")
    reads = []

    def reader(path):
        reads.append(path)

        return read_png_text(path)

    index = ImageMetadataIndex(read_text=reader)
    groups = {"None": [("ungrouped", [png, jpg, jp2])]}

    first = index.metadata_of(groups)
    second = index.metadata_of(groups)

    assert png in first
    assert jpg not in first
    assert jp2 not in first
    assert second is first
    assert reads == [png, jpg]

    _write_png(
        png,
        {"CaptureDetails": json.dumps({"filter": "Cy5"})},
        mtime=2_000,
    )
    updated = index.metadata_of({"None": [("ungrouped", [png, jpg])]})

    assert matches_metadata_filter(updated[png], "filter:Cy5") is True
    assert reads == [png, jpg, png]


def test_image_name_and_metadata_combine_with_type_and_depth_and_preserve_selection(
    monkeypatch, tmp_path
):
    captures = tmp_path / "captures"
    fam_16 = _write_png(
        captures / "Run_a" / "16bit_raw" / "fam_01.png",
        {"CaptureDetails": json.dumps({"filter": "FAM", "gain": 12})},
        mtime=1_000,
        bits=16,
    )
    cy5_16 = _write_png(
        captures / "Run_a" / "16bit_raw" / "cy5_02.png",
        {"CaptureDetails": json.dumps({"filter": "Cy5", "gain": 12})},
        mtime=1_100,
        bits=16,
    )
    fam_8 = _write_png(
        captures / "Run_b" / "display" / "fam_03.png",
        {"CaptureDetails": json.dumps({"filter": "FAM", "gain": 4})},
        mtime=1_200,
        bits=8,
    )
    controller, model = _viewer_over(monkeypatch, captures)

    model.selected_subdirectory = IMAGE_GROUP_ALL
    model.selected_burst = "Run_a"
    model.current_path = str(cy5_16)

    # Filter keeps current image: selection is preserved without jumping.
    model.image_metadata_filter = "gain:12"

    assert model.paths == [fam_16, cy5_16]
    assert model.current_path == str(cy5_16)
    assert model.selected_image == "cy5_02.png"
    assert model.image_groups_title == "Image Groups (1 filter active)"
    assert model.experiment_filters_title == "Filter by"

    # Combining with image name filter narrows further and moves off hidden image.
    model.image_name_filter = "fam*"

    assert model.paths == [fam_16]
    assert model.current_path == str(fam_16)
    assert model.image_groups_title == "Image Groups (2 filters active)"
    assert model.experiment_filters_title == "Filter by"

    # Combining with file type filter drops Run_a and lands on nothing.
    model.shown_file_types = [FILE_TYPE_PNG_8_BIT]

    assert model.paths == []
    assert model.selected_image == ""
    assert model.position_text == ""

    # Clearing metadata filter reveals the 8-bit FAM image in Run_b.
    model.image_metadata_filter = ""

    assert model.paths == [fam_8]
    assert model.current_path == str(fam_8)

    # Restoring all file types and clearing name filter keeps fam_8 selected.
    model.shown_file_types = [FILE_TYPE_PNG_16_BIT, FILE_TYPE_PNG_8_BIT]
    model.image_name_filter = ""

    assert model.current_path == str(fam_8)
    assert model.image_groups_title == "Image Groups"
    assert model.experiment_filters_title == "Filter by"

    # Stepping traverses only filtered images across sessions.
    model.image_metadata_filter = "filter:FAM"
    model.selected_burst = "Run_a"
    model.current_path = str(fam_16)

    assert model.position_text == "1/2"

    controller.step(1)

    assert model.current_path == str(fam_8)
    assert model.position_text == "2/2"

    # Depth limit composes with metadata filter.
    model.folder_depth = "1"
    controller.rescan()

    assert model.paths == []
    assert model.subdirectory_names == []


def test_rescan_refreshes_updated_metadata_and_show_image_clears_hiding_filters(
    monkeypatch, tmp_path
):
    captures = tmp_path / "captures"
    img_a = _write_png(
        captures / "Run_a" / "16bit_raw" / "alpha.png",
        {"CaptureDetails": json.dumps({"filter": "FAM"})},
        mtime=1_000,
    )
    img_b = _write_png(
        captures / "Run_a" / "16bit_raw" / "beta.png",
        {"CaptureDetails": json.dumps({"filter": "Cy5"})},
        mtime=1_100,
    )
    controller, model = _viewer_over(monkeypatch, captures)
    # Force every rescan to re-walk instead of reusing cached folder mtimes.
    controller._capture_folders.full_walk_interval_s = 0.0

    model.image_metadata_filter = "filter:Cy5"
    assert model.paths == [img_b]

    # Rewriting alpha.png in place moves its mtime past beta.png: readiness
    # holds the changed file back on the first rescan until the next scan
    # sees its signature stable, then discovery sorts chronologically.
    _write_png(
        img_a,
        {"CaptureDetails": json.dumps({"filter": "Cy5"})},
        mtime=2_000,
    )
    controller.rescan()

    assert model.paths == [img_b]

    controller.rescan()

    assert model.paths == [img_b, img_a]

    # show_image clears hiding name/metadata filters.
    model.image_name_filter = "beta"
    model.image_metadata_filter = "filter:FAM"

    controller.show_image(img_a)

    assert model.image_name_filter == ""
    assert model.image_metadata_filter == ""
    assert model.current_path == str(img_a)
    assert img_a in model.paths


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("exposure>49999", True),
        ("exposure>50000", False),
        ("exposure>=50000", True),
        ("exposure>=50001", False),
        ("exposure<50001", True),
        ("exposure<50000", False),
        ("exposure<=50000", True),
        ("exposure<=49999", False),
        ("exposure:>49999", True),
        ("exposure:>50000", False),
        ("exposure:>=50000", True),
        ("exposure:>=50001", False),
        ("exposure:<50001", True),
        ("exposure:<50000", False),
        ("exposure:<=50000", True),
        ("exposure:<=49999", False),
    ],
)
def test_numeric_comparison_operators_direct_and_colon_syntax(query, expected):
    entries = extract_metadata_entries(
        {"CaptureDetails": json.dumps({"exposure_us": 50000})}
    )

    assert matches_metadata_filter(entries, query) is expected


def test_parse_metadata_query_parses_numeric_comparisons():
    assert parse_metadata_query("exposure>=50000 blue:>0 temp<=-2.5") == [
        ("cmp", "exposure", ">=", 50000.0),
        ("cmp", "blue", ">", 0.0),
        ("cmp", "temp", "<=", -2.5),
    ]
    assert parse_metadata_query("exposure:>=1e4 gain<.5") == [
        ("cmp", "exposure", ">=", 10000.0),
        ("cmp", "gain", "<", 0.5),
    ]


def test_numeric_literals_equality_ranges_and_wildcard_nested_keys():
    entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "exposure_us": 50000,
                    "filter": "FAM",
                    "gain": 12.0,
                    "temp": -2.5,
                    "offset": 0.5,
                    "led_intensities": {"blue": 40, "green": 0},
                }
            )
        }
    )

    # Negatives, decimals, leading-dot decimals, and scientific notation.
    assert matches_metadata_filter(entries, "temp<=-2.5") is True
    assert matches_metadata_filter(entries, "temp<-2.5") is False
    assert matches_metadata_filter(entries, "temp>-3.0") is True
    assert matches_metadata_filter(entries, "temp:-2.5") is True
    assert matches_metadata_filter(entries, "offset>=.5") is True
    assert matches_metadata_filter(entries, "offset>.5") is False
    assert matches_metadata_filter(entries, "exposure>=1e4") is True
    assert matches_metadata_filter(entries, "exposure:5e4") is True
    assert matches_metadata_filter(entries, "exposure<6e4") is True

    # Numeric equality matches equivalent numeric formats without substring bleed.
    assert matches_metadata_filter(entries, "gain:12") is True
    assert matches_metadata_filter(entries, "gain:12.0") is True
    assert matches_metadata_filter(entries, "blue:0") is False
    assert matches_metadata_filter(entries, "offset:0") is False
    assert matches_metadata_filter(entries, "green:0") is True
    assert matches_metadata_filter(entries, "green:0.0") is True

    # Ranges and combinations with key:value.
    assert matches_metadata_filter(entries, "exposure>=10000 exposure<60000") is True
    assert matches_metadata_filter(entries, "exposure>=10000 exposure<50000") is False
    assert matches_metadata_filter(entries, "filter:FAM exposure>=50000") is True
    assert matches_metadata_filter(entries, "filter:Cy5 exposure>=50000") is False

    # Wildcard and nested dotted keys.
    assert matches_metadata_filter(entries, "led*.blue>0") is True
    assert matches_metadata_filter(entries, "led*.green>0") is False
    assert matches_metadata_filter(entries, "CaptureDetails.exposure_us<=50000") is True
    assert matches_metadata_filter(entries, "CaptureDetails.exposure_us<50000") is False


def test_numeric_comparisons_ignore_non_numeric_values():
    entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "filter": "FAM",
                    "version": "1.0.0",
                    "enabled": True,
                    "flag_text": "true",
                    "nested": {"label": "FAM"},
                    "not_a_number": "nan",
                    "pos_inf": "inf",
                    "neg_inf": "-inf",
                }
            )
        }
    )

    for key in (
        "filter",
        "version",
        "enabled",
        "flag_text",
        "nested",
        "not_a_number",
        "pos_inf",
        "neg_inf",
    ):
        for op in (">", ">=", "<", "<="):
            assert matches_metadata_filter(entries, f"{key}{op}0") is False
            assert matches_metadata_filter(entries, f"{key}:{op}0") is False

    # A raw nested dict JSON string (even containing numbers) never parses as a number.
    dict_entries = [(("nested",), '{"blue": 40}', None)]

    for op in (">", ">=", "<", "<="):
        assert matches_metadata_filter(dict_entries, f"nested{op}0") is False

    # Exact numeric equality also never matches non-numeric strings.
    assert matches_metadata_filter(entries, "filter:0") is False
    assert matches_metadata_filter(entries, "enabled:1") is False


@pytest.mark.parametrize(
    ("query", "expected_terms"),
    [
        ("exposure>", [("text", "exposure>", False)]),
        ("exposure>=", [("text", "exposure>=", False)]),
        ("exposure:>", [("kv", "exposure", ">", False)]),
        ("exposure:>=", [("kv", "exposure", ">=", False)]),
        ("exposure>abc", [("text", "exposure>abc", False)]),
        ("exposure:>abc", [("kv", "exposure", ">abc", False)]),
        ("exposure>1e999", [("text", "exposure>1e999", False)]),
        ("exposure:>1e999", [("kv", "exposure", ">1e999", False)]),
        ("a>b", [("text", "a>b", False)]),
    ],
)
def test_malformed_or_half_typed_comparisons_degrade_safely(query, expected_terms):
    entries = extract_metadata_entries(
        {"CaptureDetails": json.dumps({"exposure_us": 50000})}
    )

    assert parse_metadata_query(query) == expected_terms
    assert matches_metadata_filter(entries, query) is False


def test_quoted_comparison_values_remain_literal_substring_matches():
    literal_entries = extract_metadata_entries({"Note": "threshold >50 reached"})
    numeric_entries = extract_metadata_entries({"Note": "100"})

    assert parse_metadata_query('note:">50"') == [("kv", "note", ">50", True)]
    assert matches_metadata_filter(literal_entries, 'note:">50"') is True
    assert matches_metadata_filter(numeric_entries, 'note:">50"') is False


def test_viewer_narrows_paths_by_numeric_metadata_comparison(monkeypatch, tmp_path):
    captures = tmp_path / "captures"
    low = _write_png(
        captures / "Run_a" / "16bit_raw" / "exp_10k.png",
        {"CaptureDetails": json.dumps({"exposure_us": 10000})},
        mtime=1_000,
    )
    mid = _write_png(
        captures / "Run_a" / "16bit_raw" / "exp_50k.png",
        {"CaptureDetails": json.dumps({"exposure_us": 50000})},
        mtime=1_100,
    )
    high = _write_png(
        captures / "Run_a" / "16bit_raw" / "exp_80k.png",
        {"CaptureDetails": json.dumps({"exposure_us": 80000})},
        mtime=1_200,
    )
    _controller, model = _viewer_over(monkeypatch, captures)

    model.image_metadata_filter = "exposure>=50000"

    assert model.paths == [mid, high]

    model.image_metadata_filter = "exposure>=10000 exposure<60000"

    assert model.paths == [low, mid]


def test_numeric_key_value_query_falls_back_to_substring_on_non_numeric_values():
    entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "filter": "Cy5",
                    "timestamp_utc": "2026_12_16-20_32_22",
                    "version": "1.0.0",
                }
            ),
            "Note": "spot 3",
        }
    )

    assert matches_metadata_filter(entries, "note:3") is True
    assert matches_metadata_filter(entries, "filter:5") is True
    assert matches_metadata_filter(entries, "timestamp_utc:2026") is True
    assert matches_metadata_filter(entries, "version:1.0") is True


def test_quantity_strings_support_numeric_comparisons_and_exact_equality():
    entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "exposure": "2000 ms",
                    "intensity": "100 %",
                    "frequency": "34599 Hz",
                    "sensor_temperature": "34.6 °C",
                    "camera_lead_time": "418 ms",
                }
            )
        }
    )
    short_exposure = extract_metadata_entries(
        {"CaptureDetails": json.dumps({"exposure": "200 ms", "intensity": "100%"})}
    )

    assert matches_metadata_filter(entries, "exposure>1500") is True
    assert matches_metadata_filter(entries, "exposure>=2000") is True
    assert matches_metadata_filter(entries, "exposure<2000") is False
    assert matches_metadata_filter(entries, "exposure<=2000") is True
    assert matches_metadata_filter(entries, "exposure:2000") is True
    assert matches_metadata_filter(entries, "exposure:200") is False
    assert matches_metadata_filter(short_exposure, "exposure:2000") is False
    assert matches_metadata_filter(short_exposure, "exposure:200") is True
    assert matches_metadata_filter(entries, "exposure:ms") is True

    assert matches_metadata_filter(entries, "intensity>=100") is True
    assert matches_metadata_filter(entries, "intensity:100") is True
    assert matches_metadata_filter(short_exposure, "intensity:100") is True
    assert matches_metadata_filter(entries, "frequency>30000") is True
    assert matches_metadata_filter(entries, "frequency<=35000") is True
    assert matches_metadata_filter(entries, "sensor_temperature>34.5") is True
    assert matches_metadata_filter(entries, "sensor_temperature<35") is True
    assert matches_metadata_filter(entries, "sensor_temperature:34.6") is True
    assert matches_metadata_filter(entries, "camera_lead_time>=400") is True
    assert matches_metadata_filter(entries, "camera_lead_time<500") is True
    assert matches_metadata_filter(entries, "camera_lead_time:418") is True


def test_json_string_ids_are_not_coerced_to_floats():
    entries = extract_metadata_entries(
        {"CaptureDetails": json.dumps({"step_dotted_id": "1.10"})}
    )

    assert matches_metadata_filter(entries, "step_dotted_id>1.2") is False
    assert matches_metadata_filter(entries, "step_dotted_id<1.2") is False
    assert matches_metadata_filter(entries, "step_dotted_id>=1.1") is False
    assert matches_metadata_filter(entries, "step_dotted_id<=1.1") is False
    assert matches_metadata_filter(entries, "step_dotted_id:1.10") is True


def test_plain_text_chunks_support_numeric_and_quantity_comparisons():
    entries = extract_metadata_entries({"Exposure": "50000", "Temp": "34.6 °C"})

    assert matches_metadata_filter(entries, "exposure>=50000") is True
    assert matches_metadata_filter(entries, "exposure<60000") is True
    assert matches_metadata_filter(entries, "exposure:50000") is True
    assert matches_metadata_filter(entries, "exposure:500") is False
    assert matches_metadata_filter(entries, "temp>34") is True
    assert matches_metadata_filter(entries, "temp<=34.6") is True
    assert matches_metadata_filter(entries, "temp:34.6") is True


def test_spaced_numeric_comparisons_and_half_typed_inputs():
    assert parse_metadata_query("exposure > 1000") == [("cmp", "exposure", ">", 1000.0)]
    assert parse_metadata_query("exposure >= 2000") == [
        ("cmp", "exposure", ">=", 2000.0)
    ]
    assert parse_metadata_query("exposure: >= 2000") == [
        ("cmp", "exposure", ">=", 2000.0)
    ]
    assert parse_metadata_query("exposure >=2000") == [
        ("cmp", "exposure", ">=", 2000.0)
    ]
    assert parse_metadata_query("exposure>= 2000") == [
        ("cmp", "exposure", ">=", 2000.0)
    ]
    assert parse_metadata_query("exposure:>= 2000") == [
        ("cmp", "exposure", ">=", 2000.0)
    ]
    assert parse_metadata_query("exposure: >=2000") == [
        ("cmp", "exposure", ">=", 2000.0)
    ]
    assert parse_metadata_query("gain < 250") == [("cmp", "gain", "<", 250.0)]
    assert parse_metadata_query("exposure >= 1000 exposure <= 2000") == [
        ("cmp", "exposure", ">=", 1000.0),
        ("cmp", "exposure", "<=", 2000.0),
    ]
    assert parse_metadata_query('"exposure > 50"') == [("text", "exposure > 50", True)]

    entries = extract_metadata_entries(
        {"CaptureDetails": json.dumps({"exposure": "2000 ms", "gain": 120})}
    )

    for query in (
        "exposure > 1000",
        "exposure >= 2000",
        "exposure: >= 2000",
        "exposure >=2000",
        "exposure>= 2000",
        "exposure:>= 2000",
        "exposure: >=2000",
        "gain < 250",
        "exposure >= 1000 exposure <= 2000",
    ):
        assert matches_metadata_filter(entries, query) is True

    assert matches_metadata_filter(entries, "exposure > 2000") is False
    assert matches_metadata_filter(entries, "gain < 100") is False
    assert matches_metadata_filter(entries, "exposure >= 1000 exposure < 2000") is False
    assert matches_metadata_filter(entries, '"exposure > 50"') is False

    for half_typed, expected_terms in (
        ("exposure >", [("text", "exposure", False), ("text", ">", False)]),
        (
            "exposure > abc",
            [
                ("text", "exposure", False),
                ("text", ">", False),
                ("text", "abc", False),
            ],
        ),
        (
            "exposure >= abc",
            [
                ("text", "exposure", False),
                ("text", ">=", False),
                ("text", "abc", False),
            ],
        ),
    ):
        assert parse_metadata_query(half_typed) == expected_terms
        assert matches_metadata_filter(entries, half_typed) is False


def test_huge_json_integer_does_not_overflow():
    entries = extract_metadata_entries(
        {"CaptureDetails": json.dumps({"huge": 10**400})}
    )

    assert len(entries) == 1
    assert entries[0][2] is None
    assert matches_metadata_filter(entries, "huge>0") is False
    assert matches_metadata_filter(entries, "huge<0") is False


def test_quantity_strings_with_exponent_and_symbol_units():
    entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "accel": "9.8 m/s^2",
                    "area": "10 cm^2",
                    "rate": "5 s⁻¹",
                    "pulse": "500 µs",
                    "snr": "12.5 dB",
                    "temp": "34.6°C",
                }
            )
        }
    )

    assert matches_metadata_filter(entries, "accel > 9") is True
    assert matches_metadata_filter(entries, "accel < 10") is True
    assert matches_metadata_filter(entries, "accel:9.8") is True
    assert matches_metadata_filter(entries, "area >= 10") is True
    assert matches_metadata_filter(entries, "area < 10") is False
    assert matches_metadata_filter(entries, "area:10") is True
    assert matches_metadata_filter(entries, "rate >= 5") is True
    assert matches_metadata_filter(entries, "rate > 5") is False
    assert matches_metadata_filter(entries, "rate:5") is True
    assert matches_metadata_filter(entries, "pulse >= 500") is True
    assert matches_metadata_filter(entries, "pulse:500") is True
    assert matches_metadata_filter(entries, "snr > 12") is True
    assert matches_metadata_filter(entries, "snr:12.5") is True
    assert matches_metadata_filter(entries, "temp > 34") is True
    assert matches_metadata_filter(entries, "temp:34.6") is True


def test_prose_and_identifier_strings_are_not_parsed_as_quantities():
    entries = extract_metadata_entries(
        {
            "Note": "30 spots",
            "CaptureDetails": json.dumps(
                {
                    "step_description": "30 wash",
                    "dims": "10x20",
                    "version": "1.0.0",
                    "step_id": "10.10",
                    "stamp": "2026_12_16-20_32_22",
                }
            ),
        }
    )

    assert all(numeric is None for _keys, _value, numeric in entries)
    assert matches_metadata_filter(entries, "note:3") is True
    assert matches_metadata_filter(entries, "note>10") is False
    assert matches_metadata_filter(entries, "step_description>10") is False
    assert matches_metadata_filter(entries, "step_description:wash") is True
    assert matches_metadata_filter(entries, "dims>5") is False


def test_fielded_search_prioritizes_exact_key_over_partial_matches():
    entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "exposure": "2000 ms",
                    "requested_exposure": "3500 ms",
                }
            )
        }
    )

    # Exact key ``exposure`` takes precedence over partial ``requested_exposure``.
    assert matches_metadata_filter(entries, "exposure > 2500") is False
    assert matches_metadata_filter(entries, "exposure >= 2000") is True
    assert matches_metadata_filter(entries, "exposure <= 2000") is True
    assert matches_metadata_filter(entries, "exposure:3500") is False
    assert matches_metadata_filter(entries, "exposure:2000") is True
    assert matches_metadata_filter(entries, "Exposure:2000") is True
    assert matches_metadata_filter(entries, "Exposure > 2500") is False

    # Explicit keys, dotted paths, partial fallback, and globs all still work.
    assert matches_metadata_filter(entries, "requested_exposure > 2500") is True
    assert matches_metadata_filter(entries, "requested_exposure:3500") is True
    assert matches_metadata_filter(entries, "requested > 2500") is True
    assert matches_metadata_filter(entries, "requested:3500") is True
    assert matches_metadata_filter(entries, "requested* > 2500") is True
    assert matches_metadata_filter(entries, "CaptureDetails.exposure:2000") is True
    assert matches_metadata_filter(entries, "CaptureDetails.exposure > 2500") is False
    assert (
        matches_metadata_filter(entries, "CaptureDetails.requested_exposure > 2500")
        is True
    )

    # A non-numeric exact key still wins over a numeric partial match.
    non_numeric_exact = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "exposure": "auto",
                    "requested_exposure": "3500 ms",
                }
            )
        }
    )

    assert matches_metadata_filter(non_numeric_exact, "exposure > 2500") is False
    assert matches_metadata_filter(non_numeric_exact, "exposure:auto") is True

    # Previously supported ``exposure_us`` still matches via partial fallback.
    legacy_entries = extract_metadata_entries(
        {"CaptureDetails": json.dumps({"exposure_us": 50000})}
    )

    assert matches_metadata_filter(legacy_entries, "exposure >= 50000") is True
    assert matches_metadata_filter(legacy_entries, "exposure > 50000") is False
    assert matches_metadata_filter(legacy_entries, "exposure:50000") is True
    assert (
        matches_metadata_filter(legacy_entries, "CaptureDetails.exposure_us:50000")
        is True
    )


def test_multiple_numeric_bounds_on_same_key_must_match_single_entry():
    real_entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "exposure": "2000 ms",
                    "requested_exposure": "3500 ms",
                }
            )
        }
    )

    assert (
        matches_metadata_filter(real_entries, "exposure >= 1500 exposure <= 2500")
        is True
    )
    assert (
        matches_metadata_filter(real_entries, "exposure > 2500 exposure < 4000")
        is False
    )
    assert (
        matches_metadata_filter(real_entries, "exposure > 3000 exposure < 2500")
        is False
    )

    partial_entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "min_exposure": "1000 ms",
                    "max_exposure": "3000 ms",
                }
            )
        }
    )

    assert (
        matches_metadata_filter(partial_entries, "exposure > 2000 exposure < 1500")
        is False
    )
    assert (
        matches_metadata_filter(partial_entries, "exposure >= 1500 exposure <= 2500")
        is False
    )
    assert (
        matches_metadata_filter(partial_entries, "Exposure >= 1500 exposure <= 2500")
        is False
    )
    assert (
        matches_metadata_filter(partial_entries, "exposure >= 2500 exposure <= 3500")
        is True
    )
    assert (
        matches_metadata_filter(partial_entries, "exposure >= 500 exposure <= 1500")
        is True
    )

    sibling_entries = extract_metadata_entries(
        {
            "CaptureDetails": json.dumps(
                {
                    "a": {"gain": 5},
                    "b": {"gain": 20},
                }
            )
        }
    )

    assert matches_metadata_filter(sibling_entries, "gain > 15 gain < 10") is False
    assert matches_metadata_filter(sibling_entries, "gain >= 10 gain <= 15") is False
    assert matches_metadata_filter(sibling_entries, "gain >= 15 gain <= 25") is True


def test_rescan_refreshes_metadata_panel_only_when_selected_file_changes(
    monkeypatch, tmp_path
):
    captures = tmp_path / "captures"
    img_a = _write_png(
        captures / "Run_a" / "16bit_raw" / "alpha.png",
        {"CaptureDetails": json.dumps({"filter": "FAM"})},
        mtime=1_000,
    )
    img_b = _write_png(
        captures / "Run_a" / "16bit_raw" / "beta.png",
        {"CaptureDetails": json.dumps({"filter": "Cy5"})},
        mtime=1_100,
    )
    controller, model = _viewer_over(monkeypatch, captures)
    model.current_path = str(img_a)

    assert "FAM" in model.metadata_text

    original_read_file_info = viewer_controller_mod.read_file_info
    reads = []

    def tracking_read_file_info(path):
        reads.append(str(path))

        return original_read_file_info(path)

    monkeypatch.setattr(
        viewer_controller_mod, "read_file_info", tracking_read_file_info
    )

    # Rewriting an unselected image updates the index without re-reading
    # the selected image's metadata panel.
    _write_png(
        img_b,
        {"CaptureDetails": json.dumps({"filter": "HEX"})},
        mtime=2_000,
    )
    controller.rescan()

    assert model.current_path == str(img_a)
    assert reads == []

    # Rewriting the selected image in place refreshes metadata_text even
    # though current_path is unchanged.
    _write_png(
        img_a,
        {"CaptureDetails": json.dumps({"filter": "ROX"})},
        mtime=2_100,
    )
    controller.rescan()

    assert model.current_path == str(img_a)
    assert reads == [str(img_a)]
    assert "ROX" in model.metadata_text
    assert "FAM" not in model.metadata_text


def test_rescan_refreshes_metadata_panel_when_selected_file_rewritten_unchanged(
    monkeypatch, tmp_path
):
    captures = tmp_path / "captures"
    texts = {"CaptureDetails": json.dumps({"filter": "FAM"})}
    img_a = _write_png(captures / "Run_a" / "16bit_raw" / "alpha.png", texts, 1_000)
    img_b = _write_png(captures / "Run_a" / "16bit_raw" / "beta.png", texts, 1_100)
    controller, model = _viewer_over(monkeypatch, captures)
    model.current_path = str(img_a)

    original_read_file_info = viewer_controller_mod.read_file_info
    reads = []

    def tracking_read_file_info(path):
        reads.append(str(path))

        return original_read_file_info(path)

    monkeypatch.setattr(
        viewer_controller_mod, "read_file_info", tracking_read_file_info
    )

    def rescan_with_mtime(path, mtime):
        controller._apply_discovery(
            captures,
            model.experiments,
            model.image_groups,
            {**model.image_mtimes, path: mtime},
            model.file_types,
            model.image_metadata,
            model.has_capture_sessions,
        )

    # Same metadata and file type, new mtime: only the selected file counts.
    rescan_with_mtime(img_b, 1_150.0)

    assert reads == []

    rescan_with_mtime(img_a, 1_050.0)

    assert model.current_path == str(img_a)
    assert reads == [str(img_a)]


def test_search_preserves_contributed_filter_across_transient_no_matches(
    monkeypatch, tmp_path
):
    captures = tmp_path / "captures"
    blue_16 = _write_png(
        captures / "Run_a" / "16bit_raw" / "Blue_01.png",
        {"CaptureDetails": json.dumps({"exposure_us": 50000})},
        mtime=1_000,
        bits=16,
    )
    green_8 = _write_png(
        captures / "Run_a" / "display" / "Green_02.png",
        {"CaptureDetails": json.dumps({"exposure_us": 10000})},
        mtime=1_100,
        bits=8,
    )
    wavelength_filter = SimpleNamespace(
        name="Wavelength",
        classify=lambda path: Path(path).name.split("_", 1)[0],
    )
    controller, model = _viewer_over(monkeypatch, captures)
    controller.image_filters_source = lambda: [wavelength_filter]
    controller.rescan()

    model.selected_subdirectory = IMAGE_GROUP_ALL
    model.selected_filter = "Blue"

    assert model.paths == [blue_16]

    # Half-typed metadata query produces transient zero matches without
    # dropping the wavelength selection.
    model.image_metadata_filter = "exposure >"

    assert model.paths == []
    assert model.selected_filter == "Blue"
    assert "Blue" in model.filter_names

    model.image_metadata_filter = "exposure > 20000"

    assert model.selected_filter == "Blue"
    assert model.paths == [blue_16]

    # A name search matching only Green keeps Blue selected until cleared.
    model.image_metadata_filter = ""
    model.image_name_filter = "Green"

    assert model.selected_filter == "Blue"
    assert model.paths == []

    model.image_name_filter = ""

    assert model.selected_filter == "Blue"
    assert model.paths == [blue_16]

    # Deliberate non-search change (switching subdirectories) still resets.
    model.selected_subdirectory = "display"

    assert model.selected_filter == IMAGE_FILTER_ALL
    assert model.paths == [green_8]

    # Deliberate non-search change (hiding file types) still resets.
    model.selected_subdirectory = IMAGE_GROUP_ALL
    model.selected_filter = "Blue"
    model.shown_file_types = [FILE_TYPE_PNG_8_BIT]

    assert model.selected_filter == IMAGE_FILTER_ALL
    assert model.paths == [green_8]


def test_rescan_during_search_preserves_contributed_filter(monkeypatch, tmp_path):
    captures = tmp_path / "captures"
    raw = captures / "Run_a" / "16bit_raw"
    _write_png(raw / "Blue_01.png", mtime=1_000)
    _write_png(raw / "Red_Green_02.png", mtime=1_100)
    _write_png(captures / "Run_a" / "display" / "Green_03.png", mtime=1_200)
    green_04 = _write_png(captures / "Run_a" / "display" / "Green_04.png", mtime=1_300)
    blue_05 = _write_png(captures / "Run_a" / "extra" / "Blue_05.png", mtime=1_400)
    wavelength_filter = SimpleNamespace(
        name="Wavelength",
        classify=lambda path: Path(path).name.split("_", 1)[0],
    )
    controller, model = _viewer_over(monkeypatch, captures)
    controller.image_filters_source = lambda: [wavelength_filter]
    controller._capture_folders.full_walk_interval_s = 0.0
    controller.rescan()

    model.selected_subdirectory = "16bit_raw"
    model.selected_filter = "Blue"
    model.image_name_filter = "Green"

    assert model.paths == []
    assert model.selected_filter == "Blue"

    # A rescan that keeps the selected group refreshes the filters directly.
    green_04.unlink()
    controller.rescan()

    assert model.selected_subdirectory == "16bit_raw"
    assert model.selected_filter == "Blue"

    # A rescan that drops the selected group moves it without losing Blue.
    for path in raw.iterdir():
        path.unlink()

    raw.rmdir()
    controller.rescan()

    assert model.selected_subdirectory == IMAGE_GROUP_ALL
    assert model.selected_filter == "Blue"
    assert controller._keep_filter_selection is False

    model.image_name_filter = ""

    assert model.selected_filter == "Blue"
    assert model.paths == [blue_05]


@pytest.mark.parametrize("group_survives", [True, False])
def test_rescan_during_search_resets_deleted_contributed_filter(
    monkeypatch, tmp_path, group_survives
):
    captures = tmp_path / "captures"
    raw = captures / "Run_a" / "16bit_raw"
    blue = _write_png(raw / "Blue_01.png", mtime=1_000)
    green_group = raw if group_survives else raw.with_name("display")
    green = _write_png(green_group / "Green_02.png", mtime=1_100)

    if not group_survives:
        red = _write_png(raw / "Red_Green_03.png", mtime=1_200)

    wavelength_filter = SimpleNamespace(
        name="Wavelength",
        classify=lambda path: Path(path).name.split("_", 1)[0],
    )
    controller, model = _viewer_over(monkeypatch, captures)
    controller.image_filters_source = lambda: [wavelength_filter]
    controller._capture_folders.full_walk_interval_s = 0.0
    controller.rescan()

    model.selected_subdirectory = "16bit_raw"
    model.selected_filter = "Blue"
    model.image_name_filter = " Green "

    assert model.selected_subdirectory == "16bit_raw"
    assert model.selected_filter == "Blue"
    assert model.paths == []

    blue.unlink()

    if not group_survives:
        red.unlink()
        raw.rmdir()

    controller.rescan()

    assert model.image_name_filter == " Green "
    assert model.selected_subdirectory == (
        "16bit_raw" if group_survives else IMAGE_GROUP_ALL
    )
    assert model.selected_filter == IMAGE_FILTER_ALL
    assert model.filter_names == [IMAGE_FILTER_ALL, "Green"]
    assert model.paths == [green]
    assert model.current_path == str(green)


def test_typing_search_with_all_group_reuses_cached_mtimes_without_restatting(
    monkeypatch, tmp_path
):
    captures = tmp_path / "captures"
    img_1 = _write_png(
        captures / "Run_a" / "16bit_raw" / "fam_01.png",
        {"CaptureDetails": json.dumps({"gain": 12})},
        mtime=1_000,
    )
    img_2 = _write_png(
        captures / "Run_a" / "display" / "fam_02.png",
        {"CaptureDetails": json.dumps({"gain": 12})},
        mtime=1_100,
    )
    img_3 = _write_png(
        captures / "Run_b" / "16bit_raw" / "cy5_03.png",
        {"CaptureDetails": json.dumps({"gain": 4})},
        mtime=1_200,
    )
    controller, model = _viewer_over(monkeypatch, captures)
    model.selected_subdirectory = IMAGE_GROUP_ALL
    model.selected_burst = "Run_a"

    original_stat = Path.stat
    stat_calls = []

    def tracking_stat(self, *args, **kwargs):
        if self in (img_1, img_2, img_3):
            stat_calls.append(self)

        return original_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", tracking_stat)

    model.image_name_filter = "fam"
    model.image_name_filter = "fam_0"
    model.image_metadata_filter = "gain:12"
    model.image_name_filter = ""
    model.image_metadata_filter = ""

    assert stat_calls == []
    assert model.paths == [img_1, img_2]

    # Re-walking after a file's mtime changes invalidates the cached mtimes.
    monkeypatch.setattr(Path, "stat", original_stat)
    controller._capture_folders.full_walk_interval_s = 0.0
    _write_png(
        img_1,
        {"CaptureDetails": json.dumps({"gain": 12})},
        mtime=2_000,
    )
    controller.rescan()
    controller.rescan()

    assert model.image_mtimes[img_1] == pytest.approx(2_000, abs=2)
    assert model.paths == [img_2, img_1]
