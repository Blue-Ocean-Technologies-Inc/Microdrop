# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The self-test hub panel of any device: the test table, Run / Abort, the
pre-flight check, progress, the rendered report and the figures, with slots
for what a device adds. With no slots filled it is instantiable alone against
a BaseSelfTestHubModel that has a provider
(``model.edit_traits(view=build_self_tests_view())``)."""

# Enthought library imports.
from traitsui.api import (
    EnumEditor,
    HGroup,
    InstanceEditor,
    Label,
    ListEditor,
    ProgressEditor,
    TableEditor,
    UItem,
    VGroup,
    View,
)

# Microdrop style imports.
from microdrop_style.colors import ERROR_COLOR

# Microdrop utils imports.
from microdrop_utils.markdown_browser_editor import MarkdownBrowserEditor
from microdrop_utils.traitsui_qt_helpers import CustomCheckboxColumn, ObjectColumn

# Local imports.
from ..consts import OUTPUT_VIEW_PLOTS, OUTPUT_VIEW_REPORT
from .plot_view import plot_view
from .preflight_view import preflight_view as default_preflight_view

#: Height (px) of the report browser, which scrolls its own content.
REPORT_HEIGHT_PX = 380

#: Opening size (px) of the hub window.
HUB_WIDTH_PX = 900
HUB_HEIGHT_PX = 900


class OutcomeColumn(ObjectColumn):
    """The last-result column: FAIL / ERROR in the error colour."""

    def get_text_color(self, object):
        return ERROR_COLOR if object.outcome_is_bad else super().get_text_color(object)


def build_self_tests_view(
    title="Self Tests",
    intro="",
    abort_tooltip="Stop the running test at its next step",
    save_report_tooltip="Save the report of the last run",
    row_columns=(),
    parameters_group=None,
    run_buttons=(),
    preflight_view=default_preflight_view,
    footer=None,
):
    """A new hub panel View, built from new items on every call. Slot items
    name the traits of the device's own hub model, e.g.
    ``object.parameters.voltage_points``.

    Parameters
    ----------
    title : str
        The window title.
    intro : str
        The text above the test table; empty for none.
    abort_tooltip, save_report_tooltip : str
        What Abort and Save report do on this device.
    row_columns : sequence of table columns
        Shown after the test's title; they name traits of the device's rows.
    parameters_group : Group or None
        The test parameters, between the table and the run buttons.
    run_buttons : sequence of Item
        Further buttons, after Abort.
    preflight_view : View
        The panel of the model's ``preflight``, shown while one is pending.
    footer : Group or None
        Shown below the outputs.
    """
    sections = [
        Label(intro) if intro else None,
        UItem("rows", editor=_tests_table(row_columns), enabled_when="idle"),
        parameters_group,
        _run_buttons_row(abort_tooltip, run_buttons),
        UItem(
            "preflight",
            style="custom",
            editor=InstanceEditor(view=preflight_view),
            visible_when="preflight_pending",
        ),
        _run_state(),
        _outputs_views(save_report_tooltip),
        footer,
    ]

    return View(
        VGroup(*[section for section in sections if section is not None]),
        title=title,
        resizable=True,
        scrollable=True,
        width=HUB_WIDTH_PX,
        height=HUB_HEIGHT_PX,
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
            ObjectColumn(name="title", label="Test", editable=False),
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


def _run_buttons_row(abort_tooltip, run_buttons):
    return HGroup(
        UItem("run_selected_button", enabled_when="idle"),
        UItem("run_all_button", enabled_when="idle"),
        UItem(
            "abort_button",
            enabled_when="running and not aborting",
            tooltip=abort_tooltip,
        ),
        *run_buttons,
    )


def _run_state():
    return VGroup(
        UItem("summary", style="readonly", resizable=True),
        UItem(
            "progress",
            editor=ProgressEditor(min=0, max=100),
            visible_when="running",
        ),
        UItem("step_text", style="readonly", resizable=True),
    )


def _outputs_views(save_report_tooltip):
    """The Report / Plots switch and its two views; the model picks the
    Report when a run starts."""
    report = VGroup(
        UItem(
            "object.outputs.display_markdown",
            editor=MarkdownBrowserEditor(min_height=REPORT_HEIGHT_PX),
            resizable=True,
        ),
        HGroup(
            UItem(
                "save_report_button",
                enabled_when="can_save_report",
                tooltip=save_report_tooltip,
            ),
            UItem("object.outputs.report_status", style="readonly", resizable=True),
        ),
        visible_when=f"output_view == {OUTPUT_VIEW_REPORT!r}",
    )
    plots = VGroup(
        UItem(
            "object.outputs.plots",
            resizable=True,
            style="custom",
            editor=ListEditor(
                use_notebook=True,
                page_name=".title",
                selected="selected_plot",
                view=plot_view,
                deletable=False,
            ),
        ),
        visible_when=f"output_view == {OUTPUT_VIEW_PLOTS!r}",
    )

    return VGroup(
        UItem(
            "output_view",
            style="custom",
            editor=EnumEditor(values=[OUTPUT_VIEW_REPORT, OUTPUT_VIEW_PLOTS], cols=2),
        ),
        report,
        plots,
    )
