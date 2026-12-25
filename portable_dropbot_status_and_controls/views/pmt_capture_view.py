# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""PMT Capture pane view, built from the capture-pane layout shared with
the Fluorescence Capture pane (see capture_pane_view.py): the spot table
(Spot, ticks, Gain, then the exposure slider), the run controls plus Refresh
spots, and the per-spot results paged per capture run — then two
chevron-collapsed groups of its own: the Live stream & acquire controls
(shared gain/avg/osr/Rf) and the Conversion settings. Business logic lives
in the model; this module is instantiable standalone against just the
model:

    PortableDropbotPmtCaptureModel(rows=[...]).edit_traits(view=PmtCaptureView)
"""

# Enthought library imports.
from traitsui.api import (
    EnumEditor,
    HGroup,
    Item,
    Label,
    ObjectColumn,
    TableEditor,
    UItem,
    VGroup,
    View,
)

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    PMT_EXPOSURE_S_BOUNDS,
    PMT_GAIN_BOUNDS,
    PMT_RF_OHMS_BOUNDS,
    PMT_STREAM_AVG_CHOICES,
    PMT_STREAM_OSR_CHOICES,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_HOME

# Microdrop utils imports.
from microdrop_utils.pyqtgraph_editors import LivePlotEditor
from microdrop_utils.traitsui_qt_helpers import (
    DoubleSpinBoxEditor,
    HtmlLabelEditor,
    IconButtonEditor,
    IconToggleEditor,
    LinkColumn,
    PresetButtonsEditor,
)

# Local imports.
from ..consts import (
    PMT_EXPOSURE_S_STEP,
    PMT_LIVE_PLOT_HEIGHT,
    PMT_LIVE_PLOT_MIN_WIDTH,
)
from .capture_pane_view import (
    capture_group,
    capture_row_tables,
    key_column,
    number_column,
    results_group,
    slider_column,
)

#: Boxcar averaging choices as "N (rate Hz)" — the value rate is the
#: firmware's raw 1 kHz stream divided by N. The "i:" prefix keeps
#: EnumEditor in numeric rather than alphabetical order.
_stream_avg_labels = {
    n: f"{i}:{n} ({1000 // n} Hz)" for i, n in enumerate(PMT_STREAM_AVG_CHOICES)
}

#: ADS70x6 on-chip oversampling index labels: 0 = off, n = 2**n samples.
_stream_osr_labels = {
    n: f"{n}:{'Off' if n == 0 else f'{2**n}x'}" for n in PMT_STREAM_OSR_CHOICES
}

_rf_spin_box = DoubleSpinBoxEditor(
    low=PMT_RF_OHMS_BOUNDS[0], high=PMT_RF_OHMS_BOUNDS[1], decimals=0, step=1000.0
)

#: Muted, word-wrapped help text (wraps instead of forcing the pane wide).
_hint_label = HtmlLabelEditor(
    template='<span style="color:#888; font-style:italic;">{}</span>'
)


#: The spot numbering changed with motor firmware DroDri_1.0.0.25.
_SPOT_RENUMBERING_NOTE = (
    "From motor firmware DroDri_1.0.0.25 spot n is motor location n; before "
    "it location 1 was park and spot n was location n + 1. After a motor "
    "firmware upgrade, re-check saved PMT protocol steps and re-teach the "
    "positions."
)


def _spot_column():
    # "Spot n · xx.xx mm", sized so it is never elided.
    return key_column("label", "Spot", tooltip=_SPOT_RENUMBERING_NOTE)


def _setting_columns():
    return [
        number_column(
            "gain",
            "Gain",
            tooltip=f"PMT gain at this spot, {PMT_GAIN_BOUNDS[0]}–{PMT_GAIN_BOUNDS[1]}",
        ),
        slider_column(
            "exposure_s",
            "Exposure (s)",
            *PMT_EXPOSURE_S_BOUNDS,
            step=PMT_EXPOSURE_S_STEP,
            value_format="%.1f",
            span_name="exposure_max",
            tooltip="Seconds the PMT records at this spot, averaged into one result",
        ),
    ]


pmt_spot_table_manual, pmt_spot_table_attached = capture_row_tables(
    _spot_column, _setting_columns
)

#: One capture run's per-spot outcomes, read-only.
pmt_results_table = TableEditor(
    columns=[
        ObjectColumn(name="slot", label="Spot", editable=False),
        ObjectColumn(name="gain", label="Gain", editable=False),
        ObjectColumn(
            name="exposure_s", label="Exposure (s)", format="%.1f", editable=False
        ),
        ObjectColumn(name="n_samples", label="N", editable=False),
        ObjectColumn(
            name="mean_counts", label="Mean (counts)", format="%.1f", editable=False
        ),
        ObjectColumn(
            name="sd_counts", label="SD (counts)", format="%.1f", editable=False
        ),
        ObjectColumn(name="mean_voltage", label="Mean voltage", editable=False),
        ObjectColumn(name="mean_current", label="Mean current", editable=False),
        # Click to open the CSV in the system's default application.
        LinkColumn(name="file", label="File", fire="open_file"),
        ObjectColumn(name="error", label="Error", editable=False),
    ],
    sortable=False,
    editable=False,
    auto_size=False,
)

capture = capture_group(
    pmt_spot_table_manual,
    pmt_spot_table_attached,
    park_label="Park PMT",
    extra_buttons=(
        UItem(
            "refresh_button",
            tooltip="Re-read the PMT spot positions from the motor board. "
            + _SPOT_RENUMBERING_NOTE,
            enabled_when="connected and not busy",
        ),
    ),
)

results = results_group(pmt_results_table)

live = VGroup(
    HGroup(
        UItem(
            "show_live",
            editor=IconToggleEditor(),
            tooltip="Show or hide the live stream and buffered acquire controls",
        ),
        Label("Live stream & acquire"),
    ),
    VGroup(
        HGroup(
            Item(
                "gain",
                enabled_when=(
                    "connected and not capturing and not acquiring "
                    "and not protocol_running"
                ),
            ),
            Item(
                "stream_avg",
                label="Avg",
                editor=EnumEditor(values=_stream_avg_labels),
                enabled_when=(
                    "connected and not capturing and not acquiring "
                    "and not protocol_running"
                ),
            ),
            Item(
                "stream_osr",
                label="OSR",
                editor=EnumEditor(values=_stream_osr_labels),
                enabled_when=(
                    "connected and not capturing and not acquiring "
                    "and not protocol_running"
                ),
            ),
        ),
        # No fire: setting gain already live-updates a running stream. In an
        # HGroup, as a bare item among groups gets a 9px-margin wrapper.
        HGroup(
            UItem(
                "gain_presets",
                editor=PresetButtonsEditor(target="gain"),
                tooltip="Set the gain to a preset; edit the presets in Preferences",
                enabled_when=(
                    "connected and not capturing and not acquiring "
                    "and not protocol_running"
                ),
            ),
        ),
        HGroup(
            Item(
                "live_spot",
                label="Move to",
                editor=EnumEditor(name="live_spot_labels"),
                enabled_when=(
                    "connected and not capturing and not acquiring "
                    "and not protocol_running"
                ),
            ),
            UItem(
                "home_pmt_button",
                editor=IconButtonEditor(glyph=ICON_HOME, tooltip="Home PMT"),
                enabled_when=(
                    "connected and not capturing and not acquiring "
                    "and not protocol_running"
                ),
            ),
        ),
        HGroup(
            UItem(
                "stream_start_button",
                tooltip="Power the PMT and plot its signal live until stopped",
                enabled_when="connected and not busy",
            ),
            UItem(
                "stream_stop_button",
                tooltip="Stop the live stream and power the PMT off",
                enabled_when="streaming",
            ),
            UItem(
                "acquire_button",
                tooltip="Record ~10 s at 1 kHz at the current gain and spot, "
                "saved to CSV",
                enabled_when="connected and not busy",
            ),
        ),
        VGroup(
            Item("live_units", label="Units"),
            Item("live_summary", style="readonly", label="Live"),
        ),
        UItem(
            "live_values",
            editor=LivePlotEditor(
                y_label="live_axis_label",
                height=PMT_LIVE_PLOT_HEIGHT,
                min_width=PMT_LIVE_PLOT_MIN_WIDTH,
            ),
        ),
        VGroup(Item("acquire_summary", style="readonly", label="Acquire")),
        visible_when="show_live",
    ),
)

conversion = VGroup(
    HGroup(
        UItem(
            "show_conversion",
            editor=IconToggleEditor(),
            tooltip="Show or hide the counts-to-volts and current settings",
        ),
        Label("Conversion"),
    ),
    VGroup(
        Item(
            "rf_ohms",
            label="Rf (Ω)",
            editor=_rf_spin_box,
            enabled_when="not capturing and not acquiring and not protocol_running",
        ),
        Item("adc_display", style="readonly", label="ADC"),
        Item("vref_display", style="readonly", label="Vref"),
        UItem("conversion_note", editor=_hint_label),
        visible_when="show_conversion",
    ),
)

PmtCaptureView = View(
    VGroup(capture, results, live, conversion),
    resizable=True,
    scrollable=True,
)
