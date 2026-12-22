# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Load device SVG geometry and find routes through its electrodes."""

# Standard library imports.
import heapq
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

# Third-party imports.
from shapely.geometry import Polygon

# Microdrop utils imports.
from microdrop_utils.svg_outline import (
    SVGProcessor,
    as_valid_polygon,
    is_device_layer,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Default gap tolerance (mm) when inferring neighbours from electrode polygons
#: if the SVG carries no explicit Connections layer.
DEFAULT_NEIGHBOUR_GAP_MM = 0.5

NO_ACTIVE_DEVICE_MESSAGE = "No active device SVG is loaded; pass 'svg_path' explicitly."


@dataclass
class DeviceGeometry:
    """Represent a MicroDrop layout with electrodes, channels, and neighbours."""

    svg_path: str
    id_to_channel: dict = field(default_factory=dict)
    channel_to_ids: dict = field(default_factory=dict)
    centroids: dict = field(default_factory=dict)
    areas_mm2: dict = field(default_factory=dict)
    neighbours: dict = field(default_factory=dict)
    bounding_box_mm: tuple = (0.0, 0.0, 0.0, 0.0)
    polygons_xy: dict = field(default_factory=dict)

    def resolve_to_channels(self, electrodes=None, channels=None):
        """Resolve electrode IDs and/or channel ints into a sorted channel list."""
        resolved = set()
        unknown = []

        for eid in electrodes or []:
            if eid in self.id_to_channel and self.id_to_channel[eid] is not None:
                resolved.add(int(self.id_to_channel[eid]))
            else:
                unknown.append(str(eid))

        for ch in channels or []:
            resolved.add(int(ch))

        if unknown:
            raise ValueError(f"Unknown or unmapped electrode IDs: {unknown}")

        return sorted(resolved)

    def channels_to_electrode_ids(self, channels):
        """Map channel integers back to SVG electrode IDs (empty list if unmapped)."""
        ids = []

        for ch in channels or []:
            ids.extend(self.channel_to_ids.get(int(ch), []))

        return ids


def _find_connections_layer(root):
    """Locate an Inkscape Connections layer if the SVG defines one."""
    for child in root:
        if not child.tag.endswith("g"):
            continue

        label = ""

        for k, v in child.attrib.items():
            if k.endswith("label"):
                label = v.strip().casefold()
                break

        if label == "connections":
            return child

    return None


def _neighbours_from_polygons(polygons, gap_mm=DEFAULT_NEIGHBOUR_GAP_MM):
    """Compute symmetric neighbour adjacency by buffering polygons by half the gap."""
    ids = list(polygons.keys())
    adj = {eid: set() for eid in ids}

    if len(ids) < 2:
        return {eid: [] for eid in ids}

    # Keep a minimum tolerance even when the requested gap is zero.
    half_gap = max(float(gap_mm) * 0.5, 0.05)
    buffered = {eid: poly.buffer(half_gap) for eid, poly in polygons.items()}

    for i, eid_a in enumerate(ids):
        poly_a = buffered[eid_a]
        min_ax, min_ay, max_ax, max_ay = poly_a.bounds

        for j in range(i + 1, len(ids)):
            eid_b = ids[j]
            poly_b = buffered[eid_b]
            min_bx, min_by, max_bx, max_by = poly_b.bounds

            if max_ax < min_bx or max_bx < min_ax or max_ay < min_by or max_by < min_ay:
                continue

            if poly_a.intersects(poly_b):
                adj[eid_a].add(eid_b)
                adj[eid_b].add(eid_a)

    return {eid: sorted(nbrs) for eid, nbrs in adj.items()}


def _neighbours_from_connections(connections, centroids):
    """Match explicit connection line endpoints to their nearest electrode centroids."""
    adj = {eid: set() for eid in centroids}

    if connections is None or len(connections) == 0 or not centroids:
        return {eid: [] for eid in centroids}

    centroid_items = list(centroids.items())

    def _nearest(x, y):
        best_id = None
        best_d2 = float("inf")

        for eid, (cx, cy) in centroid_items:
            d2 = (cx - x) ** 2 + (cy - y) ** 2

            if d2 < best_d2:
                best_d2 = d2
                best_id = eid

        return best_id

    for row in connections:
        x1, y1, x2, y2 = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        src = _nearest(x1, y1)
        dst = _nearest(x2, y2)

        if src and dst and src != dst:
            adj[src].add(dst)
            adj[dst].add(src)

    return {eid: sorted(nbrs) for eid, nbrs in adj.items()}


def load_device_geometry(svg_path, *, gap_mm=DEFAULT_NEIGHBOUR_GAP_MM):
    """Parse a MicroDrop device SVG into a ``DeviceGeometry`` instance."""
    path = Path(svg_path)

    if not path.is_file():
        raise FileNotFoundError(f"Device SVG not found: {svg_path}")

    processor = SVGProcessor(str(path))
    device_layer = next(
        (child for child in processor.root if is_device_layer(child)), None
    )

    if device_layer is None:
        raise ValueError(f"SVG {svg_path} has no Device layer")

    raw_electrodes = processor.svg_to_electrodes(device_layer)
    id_to_channel = {}
    channel_to_ids = {}
    polygons = {}
    polygons_xy = {}
    centroids = {}
    areas_mm2 = {}

    for eid, edata in raw_electrodes.items():
        id_to_channel[eid] = edata.channel

        if edata.channel is not None:
            channel_to_ids.setdefault(int(edata.channel), []).append(eid)

        pts = edata.path

        if len(pts) >= 3:
            poly = as_valid_polygon(Polygon(pts))
            polygons[eid] = poly
            c = poly.centroid
            centroids[eid] = (round(float(c.x), 4), round(float(c.y), 4))
            areas_mm2[eid] = float(poly.area)
            polygons_xy[eid] = [
                [round(float(x), 4), round(float(y), 4)]
                for x, y in poly.exterior.coords
            ]
        elif len(pts) > 0:
            centroids[eid] = (
                round(float(pts[:, 0].mean()), 4),
                round(float(pts[:, 1].mean()), 4),
            )
            areas_mm2[eid] = 0.0

    connections_layer = _find_connections_layer(processor.root)
    neighbours = {}

    if connections_layer is not None:
        connections = processor.extract_connections(connections_layer)
        neighbours = _neighbours_from_connections(connections, centroids)

    if not any(neighbours.values()):
        neighbours = _neighbours_from_polygons(polygons, gap_mm=gap_mm)

    bbox = processor.get_bounding_box()
    safe_bbox = tuple(float(v) if v is not None else 0.0 for v in bbox)

    return DeviceGeometry(
        svg_path=str(path),
        id_to_channel=id_to_channel,
        channel_to_ids=channel_to_ids,
        centroids=centroids,
        areas_mm2=areas_mm2,
        neighbours=neighbours,
        bounding_box_mm=safe_bbox,
        polygons_xy=polygons_xy,
    )


def load_active_geometry(read_global, svg_path=None, *, device_svg_path_key):
    """Load the explicit SVG or read its path using the supplied app-global key."""
    target = svg_path or read_global(device_svg_path_key, None)

    if not target:
        return None

    return load_device_geometry(target)


def resolve_device_geometry(
    read_global, svg_path=None, *, device_svg_path_key, required=False
):
    """Resolve the geometry at ``svg_path`` or the active device.

    Return None for an absent device or a missing SVG. Raise FileNotFoundError
    in either case when ``required`` is true.
    """
    try:
        geometry = load_active_geometry(
            read_global, svg_path=svg_path, device_svg_path_key=device_svg_path_key
        )
    except FileNotFoundError as error:
        if required:
            raise

        logger.debug(f"Could not load device geometry: {error}")

        return None

    if geometry is None and required:
        raise FileNotFoundError(NO_ACTIVE_DEVICE_MESSAGE)

    return geometry


def read_zones(read_global, *, zones_key):
    """Read and parse the zone snapshot using the supplied app-global key."""
    raw = read_global(zones_key, None)

    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except ValueError as error:
            logger.debug(f"Could not parse the device zones snapshot: {error}")

            return None

    return raw


def resolve_endpoint(spec, geometry, zones=None):
    """Resolve an electrode ID, channel int/str, or zone name into candidate IDs."""
    if isinstance(spec, int):
        ids = geometry.channel_to_ids.get(spec, [])

        if ids:
            return list(ids)

        raise ValueError(f"Channel {spec} is not mapped on this device")

    text = str(spec).strip()

    if text in geometry.id_to_channel:
        return [text]

    if text.isdigit():
        ids = geometry.channel_to_ids.get(int(text), [])

        if ids:
            return list(ids)

    if isinstance(zones, dict):
        regions = zones.get("regions", [])

        for region in regions if isinstance(regions, list) else []:
            if not isinstance(region, dict):
                continue

            names = [
                str(region.get("name", "")).casefold(),
                str(region.get("id", "")).casefold(),
                str(region.get("type_id", "")).casefold(),
            ]

            if text.casefold() in names:
                eids = [
                    e
                    for e in region.get("electrode_ids", [])
                    if e in geometry.id_to_channel
                ]

                if eids:
                    return eids

    raise ValueError(
        f"Could not resolve {spec!r} to an electrode ID, channel, or zone name."
    )


def find_route(
    geometry,
    start,
    goal,
    *,
    zones=None,
    avoid_electrodes=None,
    disabled_channels=None,
):
    """Find a shortest path on ``geometry.neighbours`` using A* search.

    ``start`` and ``goal`` may each be an electrode ID, a channel number, or a
    zone name from ``zones``. Disabled channels and ``avoid_electrodes`` are
    excluded from traversal.
    """
    start_ids = resolve_endpoint(start, geometry, zones=zones)
    goal_ids = set(resolve_endpoint(goal, geometry, zones=zones))

    blocked = set(avoid_electrodes or [])
    disabled_set = {int(c) for c in (disabled_channels or [])}

    for eid, ch in geometry.id_to_channel.items():
        if ch is not None and int(ch) in disabled_set:
            blocked.add(eid)

    valid_starts = [s for s in start_ids if s not in blocked]
    valid_goals = {g for g in goal_ids if g not in blocked}

    if not valid_starts:
        raise ValueError(f"Start {start!r} is blocked or disabled.")

    if not valid_goals:
        raise ValueError(f"Goal {goal!r} is blocked or disabled.")

    def _heuristic(eid):
        if eid not in geometry.centroids:
            return 0.0

        x, y = geometry.centroids[eid]
        best = float("inf")

        for g in valid_goals:
            if g not in geometry.centroids:
                return 0.0

            gx, gy = geometry.centroids[g]
            dist = math.hypot(gx - x, gy - y)

            if dist < best:
                best = dist

        return best if math.isfinite(best) else 0.0

    # A* with hop count primary cost and tiny Euclidean tie-breaker.
    heap = []
    best_cost = {}
    parent = {}

    for s in valid_starts:
        best_cost[s] = 0.0
        parent[s] = None
        heapq.heappush(heap, (_heuristic(s) * 1e-3, 0.0, s))

    found_goal = None

    while heap:
        _, g_cost, current = heapq.heappop(heap)

        if current in valid_goals:
            found_goal = current
            break

        if g_cost > best_cost.get(current, float("inf")):
            continue

        for nbr in geometry.neighbours.get(current, []):
            if nbr in blocked:
                continue

            next_cost = g_cost + 1.0

            if next_cost < best_cost.get(nbr, float("inf")):
                best_cost[nbr] = next_cost
                parent[nbr] = current
                priority = next_cost + _heuristic(nbr) * 1e-3
                heapq.heappush(heap, (priority, next_cost, nbr))

    if found_goal is None:
        return {
            "found": False,
            "start_candidates": valid_starts,
            "goal_candidates": sorted(valid_goals),
            "electrodes": [],
            "channels": [],
            "hops": 0,
            "reason": "No contiguous path exists avoiding blocked/disabled electrodes.",
        }

    path = []
    node = found_goal

    while node is not None:
        path.append(node)
        node = parent[node]

    path.reverse()
    channels = [
        geometry.id_to_channel[eid]
        for eid in path
        if geometry.id_to_channel.get(eid) is not None
    ]

    return {
        "found": True,
        "electrodes": path,
        "channels": channels,
        "hops": max(0, len(path) - 1),
    }
