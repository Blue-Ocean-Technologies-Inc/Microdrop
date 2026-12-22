# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free electrode adjacency: which electrodes of a device are neighbours.

Electrodes are given as a dict of electrode id to shapely polygon. Their
neighbours come from the device's connection lines, or are inferred from the
geometry when it has none.
"""

# Standard library imports.
from collections import defaultdict
from typing import Dict, List, Set

# Third-party imports.
import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.strtree import STRtree

# Microdrop utils imports.
from microdrop_utils.shapely_helpers import sort_polygon_indices_along_line

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def electrode_neighbours(polygons, connection_lines, on_sort_failure=None):
    """Find the neighbours from ``connection_lines``, or infer them from the
    polygons when there are no lines or the lines cannot be matched.

    Returns
    -------
    (dict, bool)
        The neighbouring electrode ids by electrode id, and whether they were
        inferred.
    """
    if connection_lines is not None and len(connection_lines):
        try:
            neighbours = neighbours_from_connection_lines(
                polygons, connection_lines, on_sort_failure
            )

            return neighbours, False

        except AlgorithmError as e:
            logger.error(e)

    return neighbours_from_polygons(polygons), True


def neighbours_from_connection_lines(polygons, connection_lines, on_sort_failure=None):
    """Map each electrode id to the ids its connection lines lead to.

    ``connection_lines`` is an (N, 4) array of [x1, y1, x2, y2] endpoints, as
    ``SVGProcessor.extract_connections`` returns it. Raises AlgorithmError
    when a line cannot be matched to two electrodes; see
    PolygonNeighborFinder for ``on_sort_failure``.
    """
    finder = PolygonNeighborFinder(
        polygons=list(polygons.values()),
        lines=connection_lines,
        polygon_names=list(polygons.keys()),
        on_sort_failure=on_sort_failure,
    )

    return finder.get_polygon_neighbours()


def neighbours_from_polygons(polygons, buffer_distance=None):
    """Map each electrode id to the ids of the electrodes beside it.

    Polygons grown by ``buffer_distance`` (by default a hundredth of the mean
    electrode area) that meet are neighbours, unless they meet diagonally.
    Electrodes with no neighbours are left out.
    """
    if not polygons:
        return {}

    if buffer_distance is None:
        buffer_distance = (
            sum(polygon.area for polygon in polygons.values()) / len(polygons) / 100
        )

    neighbors = []

    for electrode_id_i, poly_i in polygons.items():
        poly_i = poly_i.buffer(buffer_distance).convex_hull

        for electrode_id_j, poly_j in polygons.items():
            poly_j = poly_j.buffer(buffer_distance).convex_hull

            if electrode_id_i != electrode_id_j and (
                poly_i.touches(poly_j) or poly_i.intersects(poly_j)
            ):
                angle = np.arctan2(
                    poly_i.centroid.x - poly_j.centroid.x,
                    poly_i.centroid.y - poly_j.centroid.y,
                )

                angle = abs(np.degrees(angle))

                if angle > 90:
                    angle = 180 - angle

                # if the angle is between 30 and 70 degrees, the polygons
                # are connected diagonally so the connections are excluded
                if angle < 30 or angle > 70:
                    neighbors.append((electrode_id_i, electrode_id_j))

    return create_adjacency_dict(neighbors)


class AlgorithmError(Exception):
    """Raised when the algorithm fails to find a valid solution."""

    pass


class PolygonNeighborFinder:
    """
    Finds neighboring polygons based on intersections with a given set of lines.

    This class uses an STRtree for efficient spatial querying. It identifies pairs
    of polygons that are considered "neighbors" because a line segment intersects
    both of them.
    """

    def __init__(
        self,
        polygons: List[Polygon],
        lines: np.ndarray,
        polygon_names: List[str],
        on_sort_failure=None,
    ):
        """
        Initializes the finder with geometric and naming data.

        Args:
            polygons: A list of shapely.geometry.Polygon objects.
            lines: A NumPy array, with shape (N, 4) representing N lines with
                endpoints [x1, y1, x2, y2].
            polygon_names: A list of names corresponding to the polygons by index.
            on_sort_failure: Called as (error, line_index, line, polygons,
                indices) while the exception is being handled, when the
                polygons a line crosses cannot be ordered along it; the
                unsorted order is then used. Logs the failure by default.
        """
        if not (len(polygons) == len(polygon_names)):
            raise ValueError("Length of polygons and polygon_names must be the same.")

        self.polygons = polygons
        self.polygon_names = polygon_names
        self.lines = [LineString(line.reshape((2, 2))) for line in lines]
        self.on_sort_failure = on_sort_failure or _log_sort_failure

    def get_polygon_neighbours(
        self, max_attempts: int = 10, buffer_factor: float = 128.0
    ) -> Dict[str, List[str]]:
        """
        Attempts to find exactly two intersecting polygons for each line.

        If an immediate intersection query doesn't yield two polygons per line, this
        method iteratively buffers the polygons and retries the query until the
        condition is met or max_attempts is reached.

        Args:
            max_attempts: The maximum number of times to buffer and retry the query.
            buffer_factor: A factor used to determine the buffer size, relative to
                           the polygon's area.

        Returns:
            A dictionary mapping each polygon name to a list of its neighbors.

        Raises:
            AlgorithmError: If some intersected line still crosses fewer than
                two polygons after the last attempt.
        """
        # Start with the original polygons
        current_polygons = self.polygons

        for attempt in range(max_attempts):
            # The STRtree must be rebuilt in each iteration because the polygon
            # geometries change.
            tree = STRtree(current_polygons)

            # Query the tree to find which lines intersect which polygons.
            # Returns a 2D array: [line_indices, polygon_indices]
            query_result = tree.query(self.lines, predicate="intersects")

            line_indices, counts = np.unique(query_result[0], return_counts=True)

            # Success is when every single line is found exactly twice.
            all_lines_found = len(line_indices) == len(self.lines)
            all_lines_have_two_neighbors = np.all(counts == 2)

            if all_lines_found and all_lines_have_two_neighbors:
                logger.debug(
                    f"SUCCESS: Found solution on attempt {attempt + 1}/{max_attempts}."
                )
                return self._build_neighbor_map(query_result)

            # --- If not successful, prepare for the next attempt ---
            logger.debug(
                f"Attempt {attempt + 1}/{max_attempts} failed. Buffering polygons "
                f"and retrying buffer factor ~ {buffer_factor / (attempt + 1)}."
            )
            # Buffer each polygon by a small amount relative to its area
            current_polygons = [
                poly.buffer(poly.area / buffer_factor) for poly in current_polygons
            ]

        ###### Check if we can proceed with looser conditions #######
        logger.warning(
            f"Could not find a solution where each line intersects exactly 2 polygons "
            f"after {max_attempts} attempts."
        )

        if np.all(counts >= 2):
            logger.warning(
                "Proceeding with solution taking first and last polygon intersected "
                "by line"
            )
            return self._build_neighbor_map(query_result)

        ##### Looser conditions failed, raise error: should have a fallback
        ##### method in place to handle this
        raise AlgorithmError(
            "Could not find a solution where each line intersects at least 2 polygons "
        )

    def _build_neighbor_map(self, query_result: np.ndarray) -> Dict[str, List[str]]:
        """Build the final neighbor dictionary from the query results."""
        # Use a defaultdict or a set for easier adding
        neighbours_map: Dict[str, Set[str]] = {
            name: set() for name in self.polygon_names
        }

        # Group polygon indices by their corresponding line index
        for line_idx in range(len(self.lines)):
            # Get the indices of polygons that intersected with this line
            intersecting_poly_indices = query_result[1, query_result[0] == line_idx]

            # if more than 2 polygons found intersecting, only take polygons at
            # line start and end points: sort the polygon indices by the distance
            # of their polygon to the line start
            # then we take the first and last elements of the sorted list
            if len(intersecting_poly_indices) > 2:
                try:
                    intersecting_poly_indices = sort_polygon_indices_along_line(
                        line=self.lines[line_idx],
                        polygons=self.polygons,
                        indices=intersecting_poly_indices,
                    )

                except Exception as e:
                    self.on_sort_failure(
                        e,
                        line_idx,
                        self.lines[line_idx],
                        self.polygons,
                        intersecting_poly_indices,
                    )

            # Just take first and last ones -- endpoint polygons.
            poly1_idx, poly2_idx = (
                intersecting_poly_indices[0],
                intersecting_poly_indices[-1],
            )

            name1 = self.polygon_names[poly1_idx]
            name2 = self.polygon_names[poly2_idx]

            # Register the neighbor relationship symmetrically
            neighbours_map[name1].add(name2)
            neighbours_map[name2].add(name1)

        # Convert the sets to lists for the final output
        return {key: list(val) for key, val in neighbours_map.items()}


def create_adjacency_dict(neighbours) -> dict:
    """Build an adjacency dict from an iterable of (source, target) id pairs.

    Return each id mapped to the sorted, unique ids paired with it, in either
    direction. Skip entries that are not of length two. Raise TypeError if an
    entry has no length or the ids of one list cannot be ordered.
    """
    # Use a defaultdict to automatically handle the creation of new keys.
    adj_dict = defaultdict(list)

    # Iterate through each connection (row) in the DataFrame.
    for pairs in neighbours:
        # check if we have pairs, if not skip:
        if len(pairs) == 2:
            source = pairs[0]
            target = pairs[1]

            # Add the connection in both directions to capture the pairing.
            adj_dict[source].append(target)
            adj_dict[target].append(source)
        else:
            logger.debug(f"Skipping {pairs} due lack of elements.")

    # Remove duplicates from the lists by converting to a set and back.
    for key in adj_dict:
        adj_dict[key] = sorted(list(set(adj_dict[key])))

    # Return the result as a standard dictionary.
    return dict(adj_dict)


def _log_sort_failure(error, line_index, line, polygons, indices):
    """Log that the polygons crossed by a connection line were not ordered."""
    logger.error(
        f"Could not order polygons {list(indices)} along connection line "
        f"{line_index} ({line}): {error}. Proceeding with random endpoints...",
        exc_info=error,
    )
