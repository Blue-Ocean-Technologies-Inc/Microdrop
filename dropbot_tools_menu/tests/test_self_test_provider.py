# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The DropBot provider: a report that survives a bad result, and figures
that stay out of pyplot."""

# Standard library imports.
import math

# Third-party imports.
import pytest
from matplotlib import pyplot
from matplotlib.figure import Figure

# Enthought library imports.
from pyface.qt import QtGui, QtWidgets

# Microdrop package imports.
from dropbot_controller.consts import SELF_TEST_TITLES
from dropbot_tools_menu.self_tests.models.self_test_provider import (
    DropbotSelfTestProvider,
)

# Microdrop utils imports.
from microdrop_utils.markdown_helpers import escape_tag_like_tokens

# Local imports.
from .simulated_results import SHORTED_CHANNELS, result_message

self_test = pytest.importorskip("dropbot.self_test")

#: A line only the section of that test has.
SECTION_MARKS = {
    "system_info": "# Control board information: #",
    "test_system_metrics": "# System Metrics: #",
    "test_i2c": "# I2C scan: #",
    "test_voltage": "# Test voltage results: #",
    "test_shorts": "# Test shorts results: #",
    "test_on_board_feedback_calibration": "# Test on-board feedback calibration",
    "test_channels": "# Test channels results: #",
}


@pytest.fixture
def provider():
    return DropbotSelfTestProvider()


@pytest.fixture
def results(provider):
    """Every test's result, as the hub stores it."""
    return {
        name: provider.received_result(result_message("run", name))
        for name in SELF_TEST_TITLES
    }


def test_the_rows_are_the_drivers_tests_in_its_order(provider):
    assert [row.name for row in provider.make_rows()] == self_test.ALL_TESTS


def test_the_report_has_every_section_in_run_order(provider, results):
    report = provider.format_report(dict(reversed(results.items())))

    positions = [report.index(SECTION_MARKS[name]) for name in SELF_TEST_TITLES]

    assert positions == sorted(positions)
    assert not report.startswith("---") and "title:" not in report
    assert "<div" not in report and "failed" not in report.split("# Test channels")[0]


def test_a_single_test_is_a_report(provider, results):
    report = provider.format_report({"test_shorts": results["test_shorts"]})

    assert report.startswith(SECTION_MARKS["test_shorts"])
    assert ", ".join(str(channel) for channel in SHORTED_CHANNELS) in report
    assert "---" not in report


def test_an_errored_test_says_so_and_keeps_the_others(provider, results):
    message = result_message("run", "test_voltage", error="Timeout\nno reply")
    results["test_voltage"] = provider.received_result(message)

    report = provider.format_report(results)

    assert f"# {SELF_TEST_TITLES['test_voltage']}\n" in report
    assert "**Error**: Timeout no reply" in report
    assert SECTION_MARKS["test_voltage"] not in report
    assert SECTION_MARKS["test_channels"] in report


def test_a_result_the_driver_cannot_format_keeps_the_others(provider, results):
    del results["test_i2c"]["i2c_scan"]
    del results["test_system_metrics"]["temperature"]

    report = provider.format_report(results)

    assert report.count("**Report formatting failed**") == 1
    assert SECTION_MARKS["system_info"] in report
    assert SECTION_MARKS["test_channels"] in report


def test_the_report_renders_in_a_qt_markdown_viewer(provider, results):
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    document = QtGui.QTextDocument()
    document.setMarkdown(escape_tag_like_tokens(provider.format_report(results)))

    fixed_font = QtGui.QFontDatabase.systemFont(
        QtGui.QFontDatabase.SystemFont.FixedFont
    )
    headings, code_lines = [], []
    block = document.begin()

    while block.isValid():
        if block.blockFormat().headingLevel():
            headings.append(block.text())

        if block.blockFormat().nonBreakableLines():
            code_lines.append(block.text())
            font = block.begin().fragment().charFormat().font()
            assert font.families() == fixed_font.families()

        block = block.next()

    assert "Test voltage results:" in headings and "Test channels results:" in headings
    assert any("measured" in line and "138.7" in line for line in code_lines)


def test_received_nulls_are_nan_again_and_the_message_is_folded_in(provider):
    message = result_message("run", "test_voltage")
    message.result["measured_voltage"][1] = None

    received = provider.received_result(message)

    assert math.isnan(received["measured_voltage"][1])
    assert received["duration"] == message.duration
    assert received["utc_timestamp"] == message.utc_timestamp
    assert "error" not in received


def test_each_plottable_test_has_a_figure_outside_pyplot(provider, results):
    open_figures = pyplot.get_fignums()

    for name in provider.plottable_tests:
        figure = provider.draw_figure(name, results[name], "")

        assert isinstance(figure, Figure) and figure.axes, name

    assert pyplot.get_fignums() == open_figures


def test_an_errored_or_empty_result_has_no_figure(provider):
    for name in provider.plottable_tests:
        errored = provider.received_result(result_message("run", name, error="Timeout"))

        assert provider.draw_figure(name, errored, "") is None
        assert provider.draw_figure(name, {"duration": 1.0}, "") is None


def test_the_markdown_report_is_saved_as_shown(provider, results, tmp_path):
    target, _saved = provider.save_report(results, tmp_path / "report.md")

    assert target.read_text(encoding="utf-8") == provider.format_report(results)


def test_the_html_report_leaves_out_the_tests_in_error(
    provider, results, tmp_path, monkeypatch
):
    reported = {}

    def generate_report(results, path, force=False):
        reported[path] = (list(results), force)

    monkeypatch.setattr(self_test, "generate_report", generate_report)
    results["test_i2c"]["error"] = "Timeout"

    target, saved = provider.save_report(results, tmp_path / "report")

    names = [name for name in SELF_TEST_TITLES if name != "test_i2c"]
    assert target == tmp_path / "report.html"
    assert reported == {str(target): (names, True)}
    assert SELF_TEST_TITLES["test_i2c"] in saved


def test_the_driver_writes_the_html_report(provider, results, tmp_path):
    target, _saved = provider.save_report(results, tmp_path / "report.html")

    page = target.read_text(encoding="utf-8")

    assert pyplot.get_fignums() == []
    assert page.count("data:image/png;base64") == len(provider.plottable_tests)
    assert "Test channels results" in page


def test_an_added_suffix_never_overwrites_another_report(provider, results, tmp_path):
    (tmp_path / "report.html").write_text("earlier report")

    with pytest.raises(FileExistsError):
        provider.save_report(results, tmp_path / "report")
