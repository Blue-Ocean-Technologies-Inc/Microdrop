# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Lay out the self-test hub: the run log on top, the tests and their
controls on the left, the results on the right, in resizable panes.

With no slots filled the view is instantiable alone against a
BaseSelfTestHubModel that has a provider
(``model.edit_traits(view=build_self_tests_view())``)."""

# Enthought library imports.
from traitsui.api import (
    EnumEditor,
    Group,
    HGroup,
    HSplit,
    InstanceEditor,
    Label,
    ListEditor,
    ProgressEditor,
    Spring,
    TableEditor,
    UItem,
    VGroup,
    View,
    VSplit,
)

# Microdrop style imports.
from microdrop_style.colors import ERROR_COLOR
from microdrop_style.icons.icons import (
    ICON_DELETE,
    ICON_DESCRIPTION,
    ICON_DESELECT,
    ICON_FOLDER_OPEN,
    ICON_SELECT_All,
)

# Microdrop utils imports.
from microdrop_utils.markdown_browser_editor import MarkdownBrowserEditor
from microdrop_utils.traitsui_qt_helpers import (
    CustomCheckboxColumn,
    IconButtonEditor,
    ObjectColumn,
    collapse_header,
)

# Local imports.
from ..consts import (
    HISTORY_TABLE_HEIGHT_PX,
    OUTPUT_VIEW_BOTH,
    OUTPUT_VIEW_PLOTS,
    OUTPUT_VIEW_REPORT,
)
from .plot_view import plot_view
from .preflight_view import preflight_view as default_preflight_view

#: First opening size (px) of the hub window; the controller caps it on a
#: small display.
HUB_WIDTH_PX = 1100
HUB_HEIGHT_PX = 800

#: TraitsUI wraps a read-only label only when it is resizable, which also
#: stretches its row, or has a height. This one is too small to count in the
#: pane's share of the split.
WRAP_ONLY_HEIGHT = 0.001

#: Preference keys of the divider positions. A change of the pane structure
#: needs new ones: TraitsUI restores a saved position as it is.
RESULTS_SPLIT_ID = "tests_controls_beside_results"
TESTS_CONTROLS_SPLIT_ID = "tests_above_controls"
REPORT_PLOTS_SPLIT_ID = "report_above_plots"
SPLIT_IDS = (RESULTS_SPLIT_ID, TESTS_CONTROLS_SPLIT_ID, REPORT_PLOTS_SPLIT_ID)

#: Ends the id of a folding section's group, after its trait's name.
SECTION_ID_SUFFIX = "_section"

FRAMELESS_SCROLL_STYLE = "QScrollArea { border: none; }"


class OutcomeColumn(ObjectColumn):
    """The last-result column: FAIL / ERROR in the error colour."""

    def get_text_color(self, object):
        return ERROR_COLOR if object.outcome_is_bad else super().get_text_color(object)


def build_self_tests_view(
    title="Self Tests",
    intro="",
    abort_tooltip="Stop the running test at its next step",
    row_columns=(),
    parameters_group=None,
    run_buttons=(),
    preflight_view=default_preflight_view,
    setup_group=None,
    setup_label="Setup",
    footer=None,
    footer_label="More",
    view_id="self_test_hub.views.hub_view",
):
    """A new hub panel View, built from new items on every call. Slot items
    name the traits of the device's own hub model, e.g.
    ``object.parameters.voltage_points``.

    Parameters
    ----------
    title : str
        The window title.
    intro : str
        The text of the Instructions section; empty for no section.
    abort_tooltip : str
        What Abort does on this device.
    row_columns : sequence of table columns
        Shown after the test's title; they name traits of the device's rows.
    parameters_group : Group or None
        The content of the Parameters section; None for no section.
    run_buttons : sequence of Item
        Further buttons, after Abort.
    preflight_view : View
        The panel of the model's ``preflight``, shown while one is pending.
    setup_group : Group or None
        What to prepare on the device, shown after the run controls; None for
        no section.
    setup_label : str
        The header of the setup section.
    footer : Group or None
        The content of the last section of the controls; None for no section.
    footer_label : str
        The header of the footer section.
    view_id : str
        Where TraitsUI keeps the window's geometry and the dividers' positions.
    """
    instructions = Label(intro) if intro else None
    controls = _controls_pane(
        parameters_group,
        _run_buttons(abort_tooltip, run_buttons),
        _results_options(),
        preflight_view,
        _collapsible_section("show_setup", setup_label, setup_group),
        footer,
        footer_label,
    )

    return View(
        VGroup(
            *_collapsible_section("show_instructions", "Instructions", instructions),
            _run_log(),
            HSplit(
                VSplit(
                    _tests_pane(row_columns),
                    controls,
                    id=TESTS_CONTROLS_SPLIT_ID,
                ),
                VGroup(_run_log_text("showing_run"), _results_pane()),
                id=RESULTS_SPLIT_ID,
            ),
        ),
        id=view_id,
        title=title,
        resizable=True,
        width=HUB_WIDTH_PX,
        height=HUB_HEIGHT_PX,
    )


def _collapsible_section(trait, label, content):
    """The header and the folding group of ``content``; nothing when it is
    None."""

    if content is None or isinstance(content, Group) and not content.content:
        return []

    return [
        collapse_header(trait, label),
        VGroup(content, id=f"{trait}{SECTION_ID_SUFFIX}", visible_when=trait),
    ]


def _tests_pane(row_columns):
    """The bulk selection glyphs over the test table."""
    return VGroup(
        HGroup(
            UItem(
                "select_all_button",
                editor=IconButtonEditor(
                    glyph=ICON_SELECT_All, tooltip="Select every test"
                ),
            ),
            UItem(
                "deselect_all_button",
                editor=IconButtonEditor(
                    glyph=ICON_DESELECT, tooltip="Deselect every test"
                ),
            ),
            enabled_when="idle",
        ),
        UItem(
            "rows",
            id="tests_table",
            editor=_tests_table(row_columns),
            enabled_when="idle",
            resizable=True,
            springy=True,
        ),
    )


def _controls_pane(
    parameters_group,
    run_buttons,
    results_options,
    preflight_view,
    setup_section,
    footer,
    footer_label,
):
    """What the operator sets and presses. The pre-flight panel does not
    fold: a pending run waits on its Start or Cancel."""
    return VGroup(
        *_collapsible_section("show_parameters", "Parameters", parameters_group),
        *_collapsible_section("show_run_controls", "Run", run_buttons),
        VGroup(
            UItem(
                "preflight",
                style="custom",
                editor=InstanceEditor(view=preflight_view),
            ),
            visible_when="preflight_pending",
        ),
        *setup_section,
        *_collapsible_section("show_results_options", "Results", results_options),
        *_collapsible_section("show_history", "History", _history_controls()),
        *_collapsible_section("show_footer", footer_label, footer),
        VGroup(Spring()),
        scrollable=True,
        style_sheet=FRAMELESS_SCROLL_STYLE,
    )


def _tests_table(row_columns):
    return TableEditor(
        columns=[
            CustomCheckboxColumn(
                name="selected",
                label="Run",
                editable=False,
                horizontal_alignment="center",
            ),
            ObjectColumn(
                name="title", label="Test", editable=False, resize_mode="stretch"
            ),
            *row_columns,
            OutcomeColumn(name="outcome", label="Last result", editable=False),
            ObjectColumn(name="duration", label="Duration", editable=False),
        ],
        editable=True,
        sortable=False,
        deletable=False,
        show_toolbar=False,
        auto_size=True,
    )


class HistoryColumn(ObjectColumn):
    def get_tooltip(self, object):
        return object.tooltip


def _history_controls():
    return VGroup(
        HGroup(
            UItem(
                "object.history.delete_button",
                editor=IconButtonEditor(
                    glyph=ICON_DELETE, tooltip="Delete selected runs"
                ),
                enabled_when="idle and object.history.has_selection",
            ),
            UItem(
                "object.history.report_button",
                editor=IconButtonEditor(
                    glyph=ICON_DESCRIPTION,
                    tooltip="Create and open the selected run's HTML report",
                ),
                enabled_when="idle and object.history.has_single_selection",
            ),
            UItem(
                "object.history.open_button",
                editor=IconButtonEditor(
                    glyph=ICON_FOLDER_OPEN, tooltip="Open history folder"
                ),
                enabled_when="idle",
            ),
        ),
        UItem(
            "object.history.rows",
            id="history_table",
            editor=TableEditor(
                columns=[
                    HistoryColumn(name="date", label="Date", width=150),
                    HistoryColumn(name="outcome", label="Result", width=75),
                    HistoryColumn(name="tests", label="Tests", width=110),
                    HistoryColumn(name="duration", label="Duration", width=70),
                    HistoryColumn(
                        name="device", label="Board ID", resize_mode="stretch"
                    ),
                ],
                selected="object.history.selected",
                selection_mode="rows",
                editable=False,
                sortable=False,
                deletable=False,
                show_toolbar=False,
            ),
            height=-HISTORY_TABLE_HEIGHT_PX,
            resizable=False,
            enabled_when="idle",
        ),
    )


def _run_buttons(abort_tooltip, extra_buttons):
    return HGroup(
        UItem("run_selected_button", enabled_when="idle"),
        UItem("run_all_button", enabled_when="idle"),
        UItem(
            "abort_button",
            enabled_when="running and not aborting",
            tooltip=abort_tooltip,
        ),
        *extra_buttons,
    )


def _run_log():
    """What the run is doing, or how the last one ended."""
    return VGroup(
        _run_log_text("summary"),
        UItem(
            "progress",
            editor=ProgressEditor(min=0, max=100),
            visible_when="running",
            resizable=False,
        ),
        _run_log_text("step_text"),
    )


def _run_log_text(name):
    """Let a run message wrap across the window at its natural height."""
    return HGroup(
        UItem(
            name,
            style="readonly",
            height=WRAP_ONLY_HEIGHT,
            springy=True,
            visible_when=name,
        ),
    )


def _results_options():
    """Show output options and save status."""
    return VGroup(
        HGroup(
            UItem(
                "output_view",
                style="custom",
                editor=EnumEditor(
                    values=[OUTPUT_VIEW_REPORT, OUTPUT_VIEW_PLOTS, OUTPUT_VIEW_BOTH],
                    cols=3,
                ),
            ),
        ),
        # In a row of its own, a springy label takes the width, not the height.
        HGroup(
            UItem(
                "object.outputs.report_status",
                style="readonly",
                height=WRAP_ONLY_HEIGHT,
                springy=True,
                visible_when="has_report_status",
            ),
        ),
    )


def _results_pane():
    """The Report above the Plots, with a divider while both show."""
    return VSplit(
        VGroup(
            UItem(
                "object.shown_outputs.display_markdown",
                id="shown_report",
                editor=MarkdownBrowserEditor(min_height=0),
                resizable=True,
                springy=True,
            ),
            visible_when=f"showing_comparison or output_view != {OUTPUT_VIEW_PLOTS!r}",
        ),
        VGroup(
            UItem(
                "object.shown_outputs.plots",
                resizable=True,
                springy=True,
                style="custom",
                editor=ListEditor(
                    use_notebook=True,
                    page_name=".title",
                    selected="object.shown_outputs.selected_plot",
                    view=plot_view,
                    deletable=False,
                ),
            ),
            visible_when=(
                f"not showing_comparison and output_view != {OUTPUT_VIEW_REPORT!r}"
            ),
            scrollable=True,
            style_sheet=FRAMELESS_SCROLL_STYLE,
        ),
        id=REPORT_PLOTS_SPLIT_ID,
    )
