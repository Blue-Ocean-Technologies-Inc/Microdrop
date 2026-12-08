# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Experiment search: the filter narrows only the dropdown's choices."""

# Standard library imports.
from pathlib import Path

# Third-party imports.
import pytest

# Microdrop package imports.
from image_viewer.model import ImageViewerModel, matches_experiment_filter

#: Experiment folder names, oldest first, as discover_experiments lists them.
NAMES = [
    "2026_10_27-09_12_03",
    "2026_10_29-15_06_46",
    "2026_10_29-16_40_10_Calibration",
]


def _model(selected=NAMES[0]):
    experiments = [(name, Path(name) / "captures") for name in NAMES]

    return ImageViewerModel(experiments=experiments, selected_experiment=selected)


@pytest.mark.parametrize(
    "filter_text, expected",
    [
        ("", True),
        ("   ", True),
        ("calibration", True),
        ("CALIBRATION", True),
        ("10_29 16_40", True),
        ("16_40 10_29", True),
        ("10_29 09_12", False),
        ("10-29", False),
    ],
)
def test_matches_experiment_filter(filter_text, expected):
    assert matches_experiment_filter(NAMES[2], filter_text) is expected


@pytest.mark.parametrize(
    "filter_text, expected",
    [
        # A glob matches the whole name: a trailing * is a prefix match.
        ("2026*", [True, True, True]),
        ("2026_10_29*", [False, True, True]),
        ("10_29*", [False, False, False]),
        # Wildcards on both ends match anywhere in the name.
        ("*16_40*", [False, False, True]),
        ("*CALIB*", [False, False, True]),
        ("2026_10_2?-09*", [True, False, False]),
        # A /pattern/ is a regular expression searched in the name.
        (r"/-(09|15)_/", [True, True, False]),
        ("/calibration$/", [False, False, True]),
        (r"/^\d{4}_10_27/", [True, False, False]),
        # A /pattern/ keeps its spaces: one term, not two.
        ("/calibration|no such/", [False, False, True]),
        ("/09_12|no such run/ 2026*", [True, False, False]),
        # Terms of every kind must all match.
        ("2026_10_29* /calib/", [False, False, True]),
        ("*29* 15_06", [False, True, False]),
        ("/_10_/ calibration 2026*", [False, False, True]),
    ],
)
def test_matches_experiment_filter_patterns(filter_text, expected):
    assert [matches_experiment_filter(name, filter_text) for name in NAMES] == (
        expected
    )


def test_invalid_regex_falls_back_to_a_literal_substring():
    assert matches_experiment_filter("2026_10_29-run(1", "/run(1/") is True
    assert matches_experiment_filter(NAMES[2], "/run(1/") is False
    assert matches_experiment_filter(NAMES[2], "/(/") is False


def test_empty_filter_lists_every_experiment():
    assert _model().filtered_experiment_names == NAMES


def test_filter_keeps_chronological_order():
    model = _model(selected=NAMES[1])

    model.experiment_filter = "10_29"

    assert model.filtered_experiment_names == NAMES[1:]


def test_filter_keeps_the_unmatched_selection_listed_and_selected():
    model = _model(selected=NAMES[0])

    model.experiment_filter = "calibration"

    assert model.filtered_experiment_names == [NAMES[0], NAMES[2]]
    assert model.selected_experiment == NAMES[0]
    assert model.experiment_index == 0


def test_moving_the_selection_drops_the_old_unmatched_one():
    model = _model(selected=NAMES[0])
    model.experiment_filter = "calibration"

    model.selected_experiment = NAMES[2]

    assert model.filtered_experiment_names == [NAMES[2]]


def test_favourites_only_narrows_the_search_and_keeps_the_selection():
    model = _model(selected=NAMES[0])
    model.favourite_experiments = {NAMES[1], NAMES[2]}

    model.favourites_only = True

    # The unstarred selection stays listed, like an unmatched one.
    assert model.filtered_experiment_names == NAMES

    model.experiment_filter = "10_29 15"

    assert model.filtered_experiment_names == NAMES[:2]

    model.selected_experiment = NAMES[2]

    assert model.filtered_experiment_names == NAMES[1:]

    model.favourites_only = False
    model.favourite_experiments = {NAMES[1]}
    model.experiment_filter = ""

    assert model.filtered_experiment_names == NAMES
    assert model.experiment_choices == {
        NAMES[0]: NAMES[0],
        NAMES[1]: f"★ {NAMES[1]}",
        NAMES[2]: NAMES[2],
    }


def test_tag_filter_composes_with_search_and_favourites_keeping_the_selection():
    model = _model(selected=NAMES[0])
    model.tags.experiment_tags = {
        NAMES[0]: [("dye-A", "#d73a4a")],
        NAMES[1]: [("dye-A", "#d73a4a"), ("calibration", "#0075ca")],
        NAMES[2]: [("calibration", "#0075ca")],
    }

    model.tags.tag_filter = ["calibration"]

    # The selection lacks the tag but stays listed, like an unmatched one.
    assert model.filtered_experiment_names == NAMES

    model.tags.tag_filter = ["calibration", "dye-A"]

    assert model.filtered_experiment_names == NAMES[:2]

    model.experiment_filter = "16_40"

    assert model.filtered_experiment_names == [NAMES[0]]

    model.experiment_filter = ""
    model.tags.tag_filter = ["calibration"]
    model.favourite_experiments = {NAMES[2]}
    model.favourites_only = True

    assert model.filtered_experiment_names == [NAMES[0], NAMES[2]]

    model.favourites_only = False
    model.tags.tag_filter = []

    assert model.experiment_choices == {
        NAMES[0]: f"{NAMES[0]} · dye-A",
        NAMES[1]: f"{NAMES[1]} · dye-A, calibration",
        NAMES[2]: f"★ {NAMES[2]} · calibration",
    }


def test_filter_leaves_experiment_names_whole():
    model = _model()

    model.experiment_filter = "no such experiment"

    assert model.experiment_names == NAMES
    assert model.filtered_experiment_names == [NAMES[0]]
    assert model.max_experiment_number == len(NAMES)
