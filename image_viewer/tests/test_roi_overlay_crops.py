# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Exact-equivalence regressions for cropped ring_contours and inset_contours
against _contours_of on full-frame masks."""

# Third-party imports.
import cv2
import numpy as np
import pytest

# Microdrop package imports.
from image_viewer.analysis.roi_compute import (
    _contours_of,
    inset_contours,
    inset_mask,
    interior_mask,
    negative_union,
    ring_contours,
    roi_masks,
)

_FRAME_SHAPE = (96, 112)

#: (case_id, kind, geometry) covering every ROI kind across interior,
#: .5 fractional, frame-edge, negative, and out-of-frame coordinates.
_CASES = (
    ("circle_fractional", "circle", (31.5, 27.5, 12.5)),
    ("circle_negative_corner", "ellipse", (-4.5, -3.5, 16.5, 16.5, 0.0)),
    ("circle_right_edge", "ellipse", (107.5, 45.5, 14.5, 14.5, 0.0)),
    ("ellipse_rotated_fractional", "ellipse", (45.5, 49.5, 18.5, 9.5, 32.5)),
    ("ellipse_negative_top", "ellipse", (50.5, -2.5, 22.5, 11.5, 25.0)),
    ("ellipse_bottom_right", "ellipse", (108.5, 93.5, 19.5, 11.5, -35.0)),
    ("box_fractional_half", "box", (11.5, 13.5, 19.0, 17.0, 0.0, 0.0)),
    ("box_rounded_rotated", "box", (35.5, 25.5, 32.0, 20.0, 27.5, 5.5)),
    ("box_negative_overlap", "box", (-7.5, -5.5, 24.0, 21.0, 0.0, 0.0)),
    ("box_bottom_edge", "box", (88.5, 78.5, 30.0, 25.0, 15.0, 3.0)),
    ("capsule_fractional", "capsule", (52.5, 44.5, 14.5, 7.5, 19.5)),
    ("capsule_negative_left", "capsule", (-3.5, 40.5, 16.5, 8.5, 12.0)),
    (
        "polygon_fractional_half",
        "polygon",
        (15.5, 12.5, 49.5, 17.5, 41.5, 46.5, 13.5, 39.5),
    ),
    (
        "polygon_negative_and_clipped",
        "polygon",
        (-12.5, 18.5, 31.5, -9.5, 44.5, 35.5, 5.5, 42.5),
    ),
    (
        "polygon_spanning_edges",
        "polygon",
        (-15.5, 40.5, 125.5, 34.5, 125.5, 56.5, -15.5, 52.5),
    ),
    ("outside_negative", "ellipse", (-40.5, -30.5, 8.5, 8.5, 0.0)),
    ("outside_past_frame", "box", (140.5, 120.5, 20.0, 20.0, 0.0, 0.0)),
    ("degenerate_polygon", "polygon", (10.5, 10.5, 20.5, 20.5)),
)


def _assert_contours_equal(got, expected):
    assert len(got) == len(expected)

    for contour_got, contour_expected in zip(got, expected):
        assert contour_got.dtype == contour_expected.dtype
        assert np.array_equal(contour_got, contour_expected)


@pytest.mark.parametrize(("gap_px", "thickness_px"), ((0, 3), (3, 5), (12, 8)))
@pytest.mark.parametrize(
    ("_case_id", "kind", "geometry"), _CASES, ids=[case[0] for case in _CASES]
)
def test_ring_contours_match_full_mask(_case_id, kind, geometry, gap_px, thickness_px):
    _interior, full_ring = roi_masks(_FRAME_SHAPE, kind, geometry, gap_px, thickness_px)
    expected = _contours_of(full_ring)
    got = ring_contours(_FRAME_SHAPE, kind, geometry, gap_px, thickness_px)

    _assert_contours_equal(got, expected)


@pytest.mark.parametrize("inside_percent", (100, 85, 55, 10))
@pytest.mark.parametrize(
    ("_case_id", "kind", "geometry"), _CASES, ids=[case[0] for case in _CASES]
)
def test_inset_contours_match_full_mask(_case_id, kind, geometry, inside_percent):
    full_interior = interior_mask(_FRAME_SHAPE, kind, geometry)
    expected = _contours_of(inset_mask(full_interior, inside_percent))
    got = inset_contours(_FRAME_SHAPE, kind, geometry, inside_percent)

    _assert_contours_equal(got, expected)


def test_ring_contours_with_negatives_match_full_mask():
    roi = ("ellipse", (45.5, 49.5, 18.5, 14.5, 20.0))
    negatives = (
        ("ellipse", (64.5, 49.5, 7.5, 7.5, 0.0)),
        ("box", (22.5, 38.5, 10.0, 12.0, 0.0, 0.0)),
    )
    _interior, full_ring = roi_masks(_FRAME_SHAPE, *roi, gap_px=2, thickness_px=5)
    full_ring = cv2.subtract(full_ring, negative_union(_FRAME_SHAPE, negatives))
    expected = _contours_of(full_ring)
    got = ring_contours(
        _FRAME_SHAPE, *roi, gap_px=2, thickness_px=5, negatives=negatives
    )

    _assert_contours_equal(got, expected)


def test_long_ellipse_near_angle_rounding_boundary():
    shape = (400, 2200)
    geometry = (1100, 200, 1000, 20, 1.51)
    expected = _contours_of(interior_mask(shape, "ellipse", geometry))
    _assert_contours_equal(inset_contours(shape, "ellipse", geometry, 100), expected)
