# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Check device geometry and routing without a GUI or app-globals backend."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Microdrop utils imports.
from microdrop_utils.device_geometry import (
    find_route,
    load_active_geometry,
    load_device_geometry,
    read_zones,
    resolve_device_geometry,
    resolve_endpoint,
)

SVG_TEMPLATE = """<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     width="10mm" height="10mm">
  <g inkscape:label="Device">
    <path id="a" data-channels="0" d="M 0,0 H 1 V 1 H 0 Z"/>
    <path id="b" data-channels="1" d="M 1.2,0 H 2.2 V 1 H 1.2 Z"/>
    <path id="c" data-channels="2" d="M 2.4,0 H 3.4 V 1 H 2.4 Z"/>
    <path id="d" d="M 6,0 H 7 V 1 H 6 Z"/>
  </g>
  {connections}
</svg>
"""


@pytest.fixture
def device_svg(tmp_path):
    path = tmp_path / "device.svg"
    path.write_text(SVG_TEMPLATE.replace("{connections}", ""), encoding="utf-8")

    return path


def test_load_device_geometry_infers_neighbours_and_channels(device_svg):
    geometry = load_device_geometry(device_svg)

    assert geometry.id_to_channel == {"a": 0, "b": 1, "c": 2, "d": None}
    assert geometry.centroids["b"] == (1.7, 0.5)
    assert geometry.areas_mm2["b"] == pytest.approx(1)
    assert geometry.bounding_box_mm == (0, 0, 7, 1)
    assert geometry.neighbours == {"a": ["b"], "b": ["a", "c"], "c": ["b"], "d": []}
    assert geometry.resolve_to_channels(["b", "a"], ["1", 3]) == [0, 1, 3]
    assert geometry.channels_to_electrode_ids(["2", 99, 0]) == ["c", "a"]

    with pytest.raises(ValueError, match="Unknown or unmapped"):
        geometry.resolve_to_channels(["d"])


def test_explicit_connections_take_precedence(device_svg):
    connections = (
        '<g inkscape:label="Connections">'
        '<line x1="0.5" y1="0.5" x2="2.9" y2="0.5"/>'
        "</g>"
    )
    device_svg.write_text(
        SVG_TEMPLATE.replace("{connections}", connections), encoding="utf-8"
    )

    assert load_device_geometry(device_svg).neighbours == {
        "a": ["c"],
        "b": [],
        "c": ["a"],
        "d": [],
    }


def test_resolve_device_geometry_uses_explicit_path_before_global(device_svg):
    key = "test_svg_path"
    snapshot = {key: device_svg}

    geometry = load_active_geometry(snapshot.get, device_svg_path_key=key)
    assert geometry.svg_path == str(device_svg)

    def unexpected_read(key, default):
        pytest.fail(f"Unexpected read for {key}")

    geometry = resolve_device_geometry(
        unexpected_read, device_svg, device_svg_path_key=key
    )
    assert geometry.svg_path == str(device_svg)


def test_resolve_device_geometry_handles_unavailable_devices(tmp_path):
    key = "test_svg_path"
    snapshot = {}

    assert resolve_device_geometry(snapshot.get, device_svg_path_key=key) is None

    with pytest.raises(FileNotFoundError, match="No active device SVG"):
        resolve_device_geometry(snapshot.get, device_svg_path_key=key, required=True)

    snapshot[key] = tmp_path / "missing.svg"
    assert resolve_device_geometry(snapshot.get, device_svg_path_key=key) is None

    with pytest.raises(FileNotFoundError, match="Device SVG not found"):
        resolve_device_geometry(snapshot.get, device_svg_path_key=key, required=True)


@pytest.mark.parametrize("serialize", [False, True])
def test_resolve_route_from_zone_snapshot_and_channel(device_svg, serialize):
    key = "microdrop.device.zones"
    geometry = load_device_geometry(device_svg)
    zone_data = {
        "source-pad": {
            "name": "Source",
            "color": "#f5e050",
            "regions": [
                {
                    "id": "source-pad-1",
                    "electrode_ids": ["a", "unknown"],
                    "channels": [0],
                },
                {"id": "source-pad-2", "electrode_ids": ["a", "b"], "channels": [0, 1]},
            ],
        },
    }
    snapshot = {key: json.dumps(zone_data) if serialize else zone_data}
    zones = read_zones(snapshot.get, zones_key=key)

    assert resolve_endpoint("source", geometry, zones) == ["a", "b"]
    assert resolve_endpoint("SOURCE-PAD", geometry, zones) == ["a", "b"]
    assert resolve_endpoint("source-pad-1", geometry, zones) == ["a"]
    assert find_route(geometry, "source", "2", zones=zones) == {
        "found": True,
        "electrodes": ["b", "c"],
        "channels": [1, 2],
        "hops": 1,
    }
    assert not find_route(geometry, "a", 2, disabled_channels=["1"])["found"]

    snapshot[key] = "{"
    assert read_zones(snapshot.get, zones_key=key) is None


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        (99, "Channel 99 is not mapped on this device"),
        ("99", "Could not resolve '99' to an electrode ID, channel, or zone name."),
        (
            "nowhere",
            "Could not resolve 'nowhere' to an electrode ID, channel, or zone name.",
        ),
        (
            "Empty",
            "Could not resolve 'Empty' to an electrode ID, channel, or zone name.",
        ),
    ],
)
def test_resolve_endpoint_rejects_invalid_specs(device_svg, spec, message):
    geometry = load_device_geometry(device_svg)
    zones = {"empty": {"name": "Empty", "color": "#f5e050", "regions": []}}

    with pytest.raises(ValueError) as error:
        resolve_endpoint(spec, geometry, zones)

    assert str(error.value) == message


@pytest.mark.parametrize(
    ("blocking", "message"),
    [
        ({"avoid_electrodes": ["a"]}, "Start 'a' is blocked or disabled."),
        ({"disabled_channels": [0]}, "Start 'a' is blocked or disabled."),
        ({"avoid_electrodes": ["c"]}, "Goal 'c' is blocked or disabled."),
        ({"disabled_channels": [2]}, "Goal 'c' is blocked or disabled."),
    ],
)
def test_find_route_rejects_blocked_endpoints(device_svg, blocking, message):
    geometry = load_device_geometry(device_svg)

    with pytest.raises(ValueError) as error:
        find_route(geometry, "a", "c", **blocking)

    assert str(error.value) == message


@pytest.mark.parametrize(
    ("start", "goal", "message"),
    [
        ("d", "c", "Start 'd' has no channel mapping."),
        ("a", "d", "Goal 'd' has no channel mapping."),
    ],
)
def test_find_route_rejects_unmapped_endpoints(device_svg, start, goal, message):
    geometry = load_device_geometry(device_svg)

    with pytest.raises(ValueError) as error:
        find_route(geometry, start, goal)

    assert str(error.value) == message


def test_find_route_cannot_cross_an_unmapped_electrode(device_svg):
    connections = (
        '<g inkscape:label="Connections">'
        '<line x1="0.5" y1="0.5" x2="6.5" y2="0.5"/>'
        '<line x1="6.5" y1="0.5" x2="2.9" y2="0.5"/>'
        "</g>"
    )
    device_svg.write_text(
        SVG_TEMPLATE.replace("{connections}", connections), encoding="utf-8"
    )
    geometry = load_device_geometry(device_svg)

    assert geometry.neighbours["d"] == ["a", "c"]
    assert not find_route(geometry, "a", "c")["found"]


def test_find_route_reports_when_no_route_exists(device_svg):
    geometry = load_device_geometry(device_svg)

    assert find_route(geometry, "a", "c", avoid_electrodes=["b"]) == {
        "found": False,
        "start_candidates": ["a"],
        "goal_candidates": ["c"],
        "electrodes": [],
        "channels": [],
        "hops": 0,
        "reason": "No contiguous path exists avoiding blocked/disabled electrodes.",
    }
