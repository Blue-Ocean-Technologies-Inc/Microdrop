# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import tempfile
import uuid
from pathlib import Path
from xml.etree import ElementTree as ET

# Third-party imports.
import numpy as np

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import error as error_dialog
from notifications.consts import LOG_RECORDED_EXTRA

# Microdrop utils imports.
from microdrop_utils.shapely_helpers import draw_polygons_and_line

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def show_sort_failure(error, line_index, line, polygons, indices):
    """Log and show, with a debug plot, that the polygons crossed by a
    connection line could not be ordered along it.

    Must be called while ``error`` is being handled: the log record takes the
    current traceback.
    """
    # Create a unique temp filename
    # utilizing UUID to ensure no file conflicts
    temp_path = tempfile.gettempdir() / Path(f"poly_debug_{uuid.uuid4().hex[:8]}.png")

    fig, ax = draw_polygons_and_line(
        np.array(polygons)[indices],
        line,
        index_labels=list(indices),
    )

    # 1. Save the figure
    fig.tight_layout()
    ax.title.set_text("")
    fig.savefig(temp_path)

    # 2. Log the error to your backend/console
    logger.error(
        f"Error: {error}. Saving debug plot to {temp_path}. Proceeding "
        "with random endpoints...",
        exc_info=True,
        extra=LOG_RECORDED_EXTRA,
    )

    # 3. Format the polygon list for the report
    # Added a header and newlines for cleaner HTML formatting
    polygons_str = "<br><br>".join(
        [f"<b>{idx}</b>: {polygons[idx]}" for idx in indices]
    )

    # 4. Construct the URI
    uri = temp_path.as_uri()

    debug_plot = (
        f"<b>Debug Plot</b>:<br>"
        f"<a href='{uri}' target='_blank'>"
        f"  <img src='{uri}' alt='Debug Plot' style='max-width:50%; "
        "max-height: 50%; border:1px solid #ccc; cursor:zoom-in;'>"
        f"</a><br>"
        f"<small>(Click image to maximize)</small>"
    )

    # 5. Send the error report
    error_dialog(
        None,
        title="Device Loading Error",
        message=(
            f"<b>Error</b>: {error}. Proceeding with random polygon "
            "endpoints...<br><br>"
            f"{debug_plot}"
        ),
        detail=f"<b>Affected Line</b>: {line_index}: "
        f"{line}<br><br>"
        f"<b>Affected Polygons</b>:<br>{polygons_str} <br><br>",
    )


def channels_to_svg(
    old_filename, new_filename, electrode_ids_channels_map: dict[str, int], scale: float
):
    tree = ET.parse(old_filename)
    root = tree.getroot()

    electrodes = None
    for child in root:
        if "Device" in child.attrib.values():
            electrodes = child
        elif child.tag == "{http://www.w3.org/2000/svg}metadata":
            scale_element = child.find("scale")
            if scale_element is None:
                scale_element = ET.SubElement(child, "scale")

            scale_element.text = str(scale)

    if electrodes is None:
        return

    for electrode in list(electrodes):
        element_id = electrode.attrib.get("id")
        if element_id not in electrode_ids_channels_map:
            continue
        channel = electrode_ids_channels_map[element_id]
        if channel is not None:
            electrode.attrib["data-channels"] = str(channel)
        else:
            electrode.attrib.pop("data-channels", None)

    ET.indent(root, space="  ")

    tree.write(new_filename)


if __name__ == "__main__":
    # Third-party imports.
    from matplotlib import pyplot as plt
    from shapely.geometry import LineString, Polygon

    # Microdrop utils imports.
    from microdrop_utils.electrode_neighbours import PolygonNeighborFinder

    # func to plot shapely polygons and lines.
    def plot_shapes_lines(polygons, lines):
        # Create a new plot
        fig, ax = plt.subplots()

        # Plot the polygons with a semi-transparent blue color
        for poly in polygons:
            x, y = poly.exterior.xy
            ax.fill(x, y, alpha=0.5, fc="b", ec="none")

        # Plot the line with a contrasting solid red color and a thicker line width
        for line in lines:
            x, y = line.xy
            ax.plot(x, y, color="red", linewidth=3, solid_capstyle="round")

        # Set plot aspect ratio and labels for better visualization
        ax.set_aspect("equal", "box")
        ax.set_title("Shapely Polygons and Lines")
        plt.xlabel("X-axis")
        plt.ylabel("Y-axis")
        plt.grid(True)

        # Show the plot
        plt.show()

    # vertices for a square polygon
    v1 = [1.0, 1.0]
    v2 = [2.0, 1.0]
    v3 = [2.0, 0.0]
    v4 = [1.0, 0.0]

    _centers = np.array([v1, v2, v3, v4])  # square. points sep by 1 unit.

    _lines_names = ["v1-v2", "v2-v3", "v3-v4", "v1-v4", "v1-v3", "v2-v4"]

    # --- 2. Define Polygon Properties ---
    side_length = 0.8  # The side length for each square
    _polygons = []
    _polygon_names = []

    # --- 3. Construct the Polygons around Center---
    # Iterate through each center point to create a square
    for i, center in enumerate(_centers):
        cx, cy = center
        h = side_length / 2.0  # Half of the side length

        # Calculate the four corner coordinates of the square
        base_corners = [
            (cx - h, cy - h),  # Bottom-left
            (cx + h, cy - h),  # Bottom-right
            (cx + h, cy + h),  # Top-right
            (cx - h, cy + h),  # Top-left
        ]

        # Perturb each corner by adding random noise
        irregular_corners = []
        irregularity = (
            side_length / 4
        )  # How much the corners can be moved. 0=perfect square.
        for x, y in base_corners:
            noise_x = np.random.uniform(-irregularity, irregularity)
            noise_y = np.random.uniform(-irregularity, irregularity)
            irregular_corners.append((x + noise_x, y + noise_y))

        # Create the Shapely Polygon object and add it to our list
        # square = Polygon(base_corners)
        # _polygons.append(square)
        # _polygon_names.append(f"v{i + 1}")

        # Create the Shapely Polygon object
        irregular_square = Polygon(irregular_corners)

        _polygons.append(irregular_square)
        _polygon_names.append(f"v{i + 1}")

    logger.debug("-" * 1000)
    logger.debug(_polygons)
    logger.debug("-" * 1000)

    # add noise and find new threshold
    # 6 lines for a square. Includes diagonal connections.
    _lines = np.array([v1 + v2, v2 + v3, v3 + v4, v4 + v1, v1 + v3, v2 + v4])

    scale = side_length / 7

    # # add noise to the lines
    _noise = np.random.normal(0, scale, size=_lines.shape)
    _lines += _noise

    _lines_strs = [LineString(points) for points in _lines.reshape(-1, 2, 2)]

    # check validity

    expected = {
        "v1": ["v3", "v2", "v4"],
        "v2": ["v3", "v1", "v4"],
        "v3": ["v1", "v2", "v4"],
        "v4": ["v2", "v3", "v1"],
    }

    plot_shapes_lines(polygons=_polygons, lines=_lines_strs)

    util = PolygonNeighborFinder(
        polygons=_polygons,
        lines=_lines,
        polygon_names=_polygon_names,
    )

    expected = {
        "v1": ["v3", "v2", "v4"],
        "v2": ["v3", "v1", "v4"],
        "v3": ["v2", "v4", "v1"],
        "v4": ["v2", "v3", "v1"],
    }

    map = util.get_polygon_neighbours(max_attempts=1000, buffer_factor=-(2**5))

    for el in map:
        if sorted(map[el]) != sorted(expected[el]):
            print("FAIL")
            raise Exception(f"{map[el]} is not the expected map: {expected}")

    print("*" * 1000)
    print("PASS")
    print("*" * 1000)
