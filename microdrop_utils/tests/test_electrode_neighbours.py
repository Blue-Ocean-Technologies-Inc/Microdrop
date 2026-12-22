# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Electrode adjacency from connection lines and from geometry (Qt-free)."""

# Standard library imports.
import logging
from pathlib import Path

# Third-party imports.
import numpy as np
import pytest
from shapely.geometry import Point, Polygon, box

# Microdrop utils imports.
from microdrop_utils import electrode_neighbours as electrode_neighbours_module
from microdrop_utils.electrode_neighbours import (
    electrode_neighbours,
    neighbours_from_connection_lines,
    neighbours_from_polygons,
)
from microdrop_utils.svg_outline import (
    SVGProcessor,
    is_connections_layer,
    is_device_layer,
)

DEVICES_DIR = (
    Path(__file__).resolve().parents[2] / "device_viewer" / "resources" / "devices"
)

#: Spacing of the unit squares below: a gap narrow enough that diagonal
#: squares meet too once grown, so only the angle rule keeps them apart.
GRID_PITCH = 1.01


def square_row(count):
    """``count`` unit squares side by side, keyed by their index as text."""
    return {str(i): box(i * GRID_PITCH, 0, i * GRID_PITCH + 1, 1) for i in range(count)}


def load_device(name):
    """The polygons by electrode id and the connection lines of a bundled
    device."""
    processor = SVGProcessor(filename=str(DEVICES_DIR / name))
    polygons = {}
    connection_lines = None

    for child in processor.root:
        if is_device_layer(child):
            polygons = {
                electrode_id: Polygon(electrode.path.reshape(-1, 2))
                for electrode_id, electrode in processor.svg_to_electrodes(
                    child
                ).items()
            }

        elif is_connections_layer(child):
            connection_lines = processor.extract_connections(child)

    return polygons, connection_lines


def neighbour_pairs(neighbours):
    return {
        frozenset((electrode_id, neighbour))
        for electrode_id, ids in neighbours.items()
        for neighbour in ids
    }


@pytest.fixture
def failing_sort(monkeypatch):
    """Make ordering the polygons along a line fail; returns the error."""
    error = ValueError("cannot sort")

    def fail(**kwargs):
        raise error

    monkeypatch.setattr(
        electrode_neighbours_module, "sort_polygon_indices_along_line", fail
    )

    return error


def test_square_grid_infers_orthogonal_neighbours_only():
    polygons = {
        (row, column): box(
            column * GRID_PITCH,
            row * GRID_PITCH,
            column * GRID_PITCH + 1,
            row * GRID_PITCH + 1,
        )
        for row in range(3)
        for column in range(3)
    }

    neighbours = neighbours_from_polygons(polygons)

    expected = {
        (row, column): sorted(
            (other_row, other_column)
            for other_row, other_column in polygons
            if abs(row - other_row) + abs(column - other_column) == 1
        )
        for row, column in polygons
    }

    assert neighbours == expected


def test_line_ending_near_the_edge_of_a_large_electrode_is_assigned_to_it():
    # The line ends far from the large electrode's centre and close to the
    # bystander's.
    polygons = {
        "large": box(0, 0, 10, 10),
        "small": box(-1.05, 0, -0.05, 1),
        "bystander": box(-1.05, 1.1, -0.05, 2.1),
    }
    lines = np.array([[-0.55, 0.5, 0.1, 0.5]])

    neighbours = neighbours_from_connection_lines(polygons, lines)

    assert neighbours == {"large": ["small"], "small": ["large"], "bystander": []}


def test_no_polygons_have_no_neighbours():
    assert neighbours_from_polygons({}) == {}


@pytest.mark.parametrize("connection_lines", [None, [], np.empty((0, 4))])
def test_no_connection_lines_fall_back_to_inference(connection_lines):
    neighbours, inferred = electrode_neighbours(square_row(2), connection_lines)

    assert inferred
    assert neighbours == {"0": ["1"], "1": ["0"]}


def test_connection_lines_are_used_when_present():
    lines = np.array([[0.5, 0.5, GRID_PITCH + 0.5, 0.5]])

    neighbours, inferred = electrode_neighbours(square_row(3), lines)

    assert not inferred
    assert neighbours == {"0": ["1"], "1": ["0"], "2": []}


def test_line_within_one_electrode_falls_back_to_inference():
    polygons = {**square_row(2), "far": box(100, 0, 101, 1)}
    lines = np.array([[100.4, 0.5, 100.6, 0.5]])

    neighbours, inferred = electrode_neighbours(polygons, lines)

    assert inferred
    assert neighbours == {"0": ["1"], "1": ["0"]}


def test_sort_failure_is_reported_to_the_callback(failing_sort):
    polygons = square_row(3)
    lines = np.array([[0.5, 0.5, 2 * GRID_PITCH + 0.5, 0.5]])
    calls = []

    neighbours, inferred = electrode_neighbours(
        polygons, lines, on_sort_failure=lambda *args: calls.append(args)
    )

    assert len(calls) == 1

    error, line_index, line, reported_polygons, indices = calls[0]

    assert error is failing_sort
    assert line_index == 0
    assert list(line.coords) == [(0.5, 0.5), (2 * GRID_PITCH + 0.5, 0.5)]
    assert reported_polygons == list(polygons.values())
    assert sorted(indices) == [0, 1, 2]

    # The unsorted endpoints are still connected.
    assert not inferred
    assert len(neighbour_pairs(neighbours)) == 1


def test_sort_failure_is_logged_without_a_callback(failing_sort, caplog):
    lines = np.array([[0.5, 0.5, 2 * GRID_PITCH + 0.5, 0.5]])

    with caplog.at_level(logging.ERROR, logger=electrode_neighbours_module.__name__):
        neighbours_from_connection_lines(square_row(3), lines)

    assert str(failing_sort) in caplog.text


def test_bundled_device_matches_its_authored_connections():
    polygons, connection_lines = load_device("120_pin_array.svg")

    neighbours, inferred = electrode_neighbours(polygons, connection_lines)

    # The file's lines run from electrode centroid to electrode centroid.
    def electrode_centred_at(x, y):
        return min(
            polygons, key=lambda key: polygons[key].centroid.distance(Point(x, y))
        )

    authored = {
        frozenset((electrode_centred_at(x1, y1), electrode_centred_at(x2, y2)))
        for x1, y1, x2, y2 in connection_lines
    }

    assert not inferred
    assert neighbour_pairs(neighbours) == authored


def test_bundled_device_with_an_empty_connections_layer_is_inferred():
    polygons, connection_lines = load_device("pin_map.svg")

    neighbours, inferred = electrode_neighbours(polygons, connection_lines)

    # Its electrodes are too far apart for any two to be neighbours.
    assert connection_lines is None
    assert inferred
    assert neighbours == {}
