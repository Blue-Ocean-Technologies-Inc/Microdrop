# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The opened hub window: its size and place, the panes the user sizes, the
folding sections, and what it remembers between openings."""

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traitsui.api import UItem, View

# Local imports.
from ..consts import (
    OUTPUT_VIEW_BOTH,
    OUTPUT_VIEW_PLOTS,
    OUTPUT_VIEW_REPORT,
    BaseSelfTestFinished,
    SelfTestResult,
)
from ..controllers import hub_controller
from ..controllers.hub_controller import (
    PANE_MIN_EXTENT_PX,
    PANEL_MAX_SCREEN_FRACTION,
    SPLITTER_HANDLE_WIDTH_PX,
    BaseSelfTestHubController,
)
from ..models.hub_model import BaseSelfTestHubModel
from ..views.hub_view import (
    REPORT_PLOTS_SPLIT_ID,
    RESULTS_SPLIT_ID,
    TESTS_CONTROLS_SPLIT_ID,
    build_self_tests_view,
)
from .fake_provider import PLAIN_TEST, FakeSelfTestProvider


@pytest.fixture
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def controller(app, monkeypatch, tmp_path):
    """A controller whose window preferences go to a temporary folder."""
    monkeypatch.setattr("traitsui.ui.traits_home", lambda: str(tmp_path))
    monkeypatch.setattr(hub_controller, "publish_message", lambda **message: None)

    controller = BaseSelfTestHubController(
        model=BaseSelfTestHubModel(provider=FakeSelfTestProvider()),
        panel_view=build_self_tests_view(
            intro="How to run", parameters_group=UItem("run_id"), footer=UItem("run_id")
        ),
    )

    controller.model.history.root_override = tmp_path / "history"

    yield controller

    controller.close_panel()


def _open(app, controller):
    """Open the panel and let its deferred placement run; return its window."""
    controller.open_panel()
    app.processEvents()

    return controller.info.ui.control


def _splitter(controller, split_id=TESTS_CONTROLS_SPLIT_ID):
    return getattr(controller.info, split_id).splitter


def _table(controller):
    editor = controller.info.tests_table

    return editor.control


def test_the_first_opening_fits_the_screen(app, controller):
    window = _open(app, controller)
    area = window.screen().availableGeometry()
    assert window.width() <= area.width() * PANEL_MAX_SCREEN_FRACTION
    assert window.height() <= area.height() * PANEL_MAX_SCREEN_FRACTION
    assert area.contains(window.frameGeometry())


def test_the_table_grows_with_its_pane(app, controller):
    _open(app, controller)
    splitter = _splitter(controller)
    table = _table(controller)
    opening_height = table.height()

    assert splitter.opaqueResize()
    assert splitter.handleWidth() == SPLITTER_HANDLE_WIDTH_PX
    assert splitter.handle(1).cursor().shape() == QtCore.Qt.CursorShape.SplitVCursor

    splitter.window().resize(splitter.window().width(), 1200)
    app.processEvents()
    splitter.setSizes([900, 200])
    app.processEvents()

    assert table.height() > opening_height


def test_drag_resizes_before_the_mouse_is_released(app, controller):
    _open(app, controller)
    splitter = _splitter(controller)
    handle = splitter.handle(1)
    start = handle.mapToGlobal(handle.rect().center())
    end = start + QtCore.QPoint(0, 35)
    left = QtCore.Qt.MouseButton.LeftButton
    no_button = QtCore.Qt.MouseButton.NoButton
    no_modifier = QtCore.Qt.KeyboardModifier.NoModifier

    def send(event_type, point, button, buttons):
        event = QtGui.QMouseEvent(
            event_type, handle.mapFromGlobal(point), point, button, buttons, no_modifier
        )
        app.sendEvent(handle, event)

    opening_size = splitter.sizes()[0]
    send(QtCore.QEvent.Type.MouseButtonPress, start, left, left)

    try:
        send(QtCore.QEvent.Type.MouseMove, end, no_button, left)
        assert splitter.sizes()[0] > opening_size
    finally:
        send(QtCore.QEvent.Type.MouseButtonRelease, end, left, no_button)


def test_controls_and_report_scroll_in_small_panes(app, controller):
    controller.model.outputs.report_markdown = "A report paragraph.\n\n" * 50
    controller.panel_view = build_self_tests_view(
        parameters_group=UItem("run_id", height=250),
    )
    controller.model.show_parameters = True
    _open(app, controller)
    splitter = _splitter(controller)
    splitter.setSizes([600, 0])
    splitter.window().resize(splitter.window().width(), 350)
    app.processEvents()

    controls = splitter.widget(1)
    results = _splitter(controller, RESULTS_SPLIT_ID).widget(1)
    report = results.findChild(QtWidgets.QTextBrowser)

    assert controls.verticalScrollBar().maximum() > 0
    assert not report.viewport().visibleRegion().isEmpty()
    assert report.verticalScrollBar().maximum() > 0


def test_each_pane_can_shrink(app, controller):
    _open(app, controller)
    outer = _splitter(controller, RESULTS_SPLIT_ID)
    left = _splitter(controller, TESTS_CONTROLS_SPLIT_ID)

    assert outer.widget(0) is left
    assert outer.opaqueResize() and left.opaqueResize()
    assert outer.handle(1).cursor().shape() == QtCore.Qt.CursorShape.SplitHCursor

    for splitter in (outer, left):
        for index, sizes in enumerate(([0, 600], [600, 0])):
            splitter.setSizes(sizes)
            assert PANE_MIN_EXTENT_PX <= splitter.sizes()[index] <= 80


def test_the_test_column_fills_the_available_width(app, controller):
    window = _open(app, controller)
    header = _table(controller).horizontalHeader()
    widths = [header.sectionSize(index) for index in range(header.count())]
    window.resize(window.width() + 150, window.height())
    app.processEvents()

    new_widths = [header.sectionSize(index) for index in range(header.count())]

    assert new_widths[1] > widths[1]
    assert new_widths[:1] + new_widths[2:] == widths[:1] + widths[2:]
    assert header.length() == header.viewport().width()


def test_the_sections_fold_on_their_flags(app, controller):
    _open(app, controller)
    model = controller.model
    parameter, footer = (
        editor.control for editor in controller.info.ui.get_editors("run_id")
    )

    assert not parameter.isVisible() and footer.isVisible()

    model.show_parameters = True
    model.show_footer = False

    assert parameter.isVisible() and not footer.isVisible()


def test_only_nonempty_report_status_adds_space_above_the_footer(app, controller):
    window = _open(app, controller)
    ui = controller.info.ui
    (status,) = ui.get_editors("report_status")
    (output_view,) = ui.get_editors("output_view")
    (footer,) = ui.get_editors("show_footer")

    def gap():
        # The status row and its scroll pane receive separate layout requests.
        for _ in range(4):
            app.processEvents()

        origin = QtCore.QPoint()
        return (
            footer.control.mapTo(window, origin).y()
            - output_view.control.mapTo(window, origin).y()
            - output_view.control.height()
        )

    idle_gap = gap()
    assert not status.control.isVisible()

    controller.model.outputs.report_status = "Saved to self-test-report.html"
    assert gap() > idle_gap
    assert status.control.isVisible()

    controller.model.outputs.report_status = ""
    assert gap() == idle_gap
    assert not status.control.isVisible()


def test_the_output_view_shows_the_report_the_plots_or_both(app, controller):
    _open(app, controller)
    model = controller.model
    splitter = _splitter(controller, REPORT_PLOTS_SPLIT_ID)

    def shown():
        app.processEvents()

        return [size > 0 for size in splitter.sizes()]

    assert model.output_view == OUTPUT_VIEW_BOTH

    model.output_view = OUTPUT_VIEW_REPORT

    assert shown() == [True, False]

    model.output_view = OUTPUT_VIEW_BOTH
    assert shown() == [True, True]

    model.show_report()
    assert model.output_view == OUTPUT_VIEW_BOTH

    model.output_view = OUTPUT_VIEW_PLOTS
    assert shown() == [False, True]

    model.show_report()
    assert shown() == [True, False]


def test_a_run_unfolds_its_abort_button(app, controller):
    _open(app, controller)
    model = controller.model
    (abort,) = (
        editor.control for editor in controller.info.ui.get_editors("abort_button")
    )

    model.show_run_controls = False
    assert not abort.isVisible()

    model.running = True
    assert abort.isVisible()


def test_the_split_and_the_window_are_remembered(app, controller):
    window = _open(app, controller)
    window.resize(window.width() - 60, window.height() + 30)
    app.processEvents()
    splitter = _splitter(controller)
    tests, controls = splitter.sizes()
    splitter.setSizes([tests - 40, controls + 40])
    app.processEvents()
    sizes, geometry = splitter.sizes(), window.geometry()

    controller.close_panel()
    window = _open(app, controller)

    assert window.geometry() == geometry
    assert _splitter(controller).sizes() == sizes


def test_a_device_view_of_its_own_opens(app, controller):
    controller.panel_view = View(UItem("summary", id="summary_section"))

    assert _open(app, controller).isVisible()


def test_a_remembered_place_off_the_screen_is_brought_back(app, controller):
    window = _open(app, controller)
    size = window.size()
    window.move(5000, 5000)
    app.processEvents()

    controller.close_panel()
    window = _open(app, controller)

    assert window.screen().availableGeometry().contains(window.frameGeometry())
    assert window.size() == size


def test_history_selects_and_displays_the_finished_run_and_comparison(app, controller):
    _open(app, controller)
    model = controller.model
    model.show_history = True

    for title in ("Earlier test", "Latest test"):
        model.request_preflight([PLAIN_TEST])
        model.start_run()
        model.apply_result(
            SelfTestResult(run_id=model.run_id, name=PLAIN_TEST, title=title)
        )
        model.apply_finished(BaseSelfTestFinished(run_id=model.run_id))

    app.processEvents()
    history = controller.info.history_table.table_view
    browser = controller.info.shown_report.control
    assert [index.row() for index in history.selectionModel().selectedRows()] == [0]
    assert "Latest test" in browser.toPlainText()

    select_row = QtCore.QItemSelectionModel.SelectionFlag
    selection = history.selectionModel()
    earlier = history.model().index(1, 0)
    selection.select(earlier, select_row.ClearAndSelect | select_row.Rows)
    app.processEvents()

    assert "Earlier test" in browser.toPlainText()

    latest = history.model().index(0, 0)
    selection.select(latest, select_row.Select | select_row.Rows)
    model.output_view = OUTPUT_VIEW_PLOTS
    app.processEvents()

    assert model.showing_comparison
    assert browser.isVisible()
    assert "No verdict" in browser.toPlainText()
    assert _splitter(controller, REPORT_PLOTS_SPLIT_ID).sizes()[1] == 0

    model.request_preflight([PLAIN_TEST])
    app.processEvents()
    assert not history.isEnabled()

    model.start_run()
    app.processEvents()
    assert not model.history.selected
    assert not browser.toPlainText().strip()
