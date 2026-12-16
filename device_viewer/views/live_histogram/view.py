# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Live Histogram pane: the plot, and on its left a side panel that a
full-height chevron button at the pane's left edge reveals, like the image
viewer's sidebar (collapsed by default, as the pane docks wide and short).
A draggable divider splits the panel from the plot. The panel scrolls, and
stacks two collapsible sections: the display controls (with the region
glyphs) and the exposure readouts.
Instantiable standalone against the model:
``LiveHistogramModel().edit_traits(view=LiveHistogramView)``."""

# Enthought library imports.
from traitsui.api import (
    ButtonEditor,
    HGroup,
    HSplit,
    Item,
    Label,
    Spring,
    UItem,
    VGroup,
    View,
)

# Microdrop style imports.
from microdrop_style.button_styles import SLIM_NARROW_BUTTON_STYLE
from microdrop_style.icons.icons import ICON_CROP, ICON_RESTORE

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import (
    IconButtonEditor,
    IconToggleEditor,
    InPlaceToggleEditor,
    SlidingToggleEditor,
    SteppedSliderEditor,
)

# Local imports.
from ...consts import LIVE_HISTOGRAM_PLOT_STYLES, LIVE_HISTOGRAM_RATE_BOUNDS_HZ
from .histogram_widget import LiveHistogramPlotEditor

#: Width (px) the side panel opens at, before the user drags its divider.
SIDE_PANEL_WIDTH_PX = 300

# Full stretch: the plot takes every spare pixel the pane has.
plot = UItem(
    "counts",
    editor=LiveHistogramPlotEditor(),
    width=1.0,
    height=1.0,
    resizable=True,
)

#: Fixed width of a sliding switch (the Toggle's own size hint); stretched,
#: it pushes the state name on its right away from it.
SWITCH_WIDTH = -58

# Each two-state choice is a sliding switch with its off state named on the
# left and its on state on the right.
switches = HGroup(
    HGroup(
        Label("Luma"),
        UItem(
            "channel_mode",
            editor=SlidingToggleEditor(on_value="rgb", off_value="luma"),
            width=SWITCH_WIDTH,
            tooltip="Plot brightness (luma), or the red, green, and blue channels",
        ),
        Label("RGB"),
    ),
    Spring(width=24, springy=False),
    HGroup(
        Label("Bars"),
        UItem(
            "plot_style",
            editor=SlidingToggleEditor(
                on_value=LIVE_HISTOGRAM_PLOT_STYLES[1],
                off_value=LIVE_HISTOGRAM_PLOT_STYLES[0],
            ),
            width=SWITCH_WIDTH,
            tooltip=(
                "Filled bars per level, or just the density curve (cheaper to draw)"
            ),
        ),
        Label("Curve"),
    ),
    Spring(),
    # The crop glyph looks pressed while a region applies, so a partial
    # histogram never passes for the whole frame.
    UItem(
        "pick_region",
        editor=IconButtonEditor(
            glyph=ICON_CROP,
            checked_name="region_active",
            tooltip="Select the region of the frame the histogram covers",
        ),
    ),
    UItem(
        "clear_region",
        editor=IconButtonEditor(
            glyph=ICON_RESTORE, tooltip="Cover the whole frame again"
        ),
        enabled_when="region_active",
    ),
)

feed_controls = HGroup(
    UItem(
        "log_y",
        editor=InPlaceToggleEditor(on_label="Log Y", off_label="Linear Y"),
        tooltip="Logarithmic count axis",
    ),
    UItem(
        "paused",
        editor=InPlaceToggleEditor(on_label="Paused", off_label="Live"),
        tooltip="Freeze the histogram",
    ),
    UItem(
        "rate_hz",
        editor=SteppedSliderEditor(
            low=LIVE_HISTOGRAM_RATE_BOUNDS_HZ[0],
            high=LIVE_HISTOGRAM_RATE_BOUNDS_HZ[1],
            step=1,
            integer=True,
            format="%d Hz",
        ),
        tooltip="Histogram updates per second",
        springy=True,
    ),
)


def _collapse_header(trait, label):
    """A section header whose arrow toggles the Bool ``trait`` that the
    section's ``visible_when`` reads, like the sidebar sections."""
    return HGroup(UItem(trait, editor=IconToggleEditor()), Label(label))


options_header = _collapse_header("show_options", "Options")

options = VGroup(switches, feed_controls, visible_when="show_options")

stats_header = _collapse_header("show_stats", "Statistics")

readouts = VGroup(
    VGroup(
        Item("status_text", style="readonly", label="Feed"),
        Item(
            "clipping_text",
            style="readonly",
            label="Clipped",
            tooltip="Share of pixels at the darkest and the brightest level",
        ),
    ),
    VGroup(
        Item("mean_text", style="readonly", label="Mean"),
        Item(
            "range_text",
            style="readonly",
            label="1–99 %",
            tooltip="Levels below which 1 % and 99 % of the pixels fall",
        ),
        columns=2,
    ),
    VGroup(
        Item(
            "region_text",
            style="readonly",
            label="Region",
            tooltip="The part of the frame the histogram covers, in camera pixels",
        ),
    ),
    visible_when="show_stats",
)

# A narrow full-height reveal column at the left edge, like the image viewer's.
reveal_column = VGroup(
    UItem(
        "toggle_sidebar_button",
        style="custom",
        springy=True,
        editor=ButtonEditor(label_value="sidebar_glyph"),
        style_sheet=SLIM_NARROW_BUTTON_STYLE,
        tooltip="Hide or show the options and statistics",
    ),
)

# Scrolls on its own, so the sections never set the pane's minimum height.
side_panel = VGroup(
    options_header,
    options,
    stats_header,
    readouts,
    # The splitter opens the panel at this width (a group takes its width from
    # its items); dragged narrower, the panel scrolls rather than crush the
    # controls. Takes the spare height, so the sections stay packed at the top.
    Spring(width=SIDE_PANEL_WIDTH_PX),
    visible_when="show_sidebar",
    scrollable=True,
)

# The image viewer's layout: the user drags the divider between the panel and
# the plot; hiding the panel hides the divider, and the plot takes the width.
LiveHistogramView = View(
    HGroup(
        reveal_column,
        HSplit(
            side_panel,
            VGroup(plot),
        ),
    ),
    resizable=True,
)
