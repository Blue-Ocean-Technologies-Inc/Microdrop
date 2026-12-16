# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The DropBot's self tests for the shared hub, with the driver's own plot
and report code."""

# Standard library imports.
import re
import textwrap
from pathlib import Path

# Enthought library imports.
from traits.api import HasTraits, Instance, List, Str, Tuple, provides

# Microdrop package imports.
from dropbot_controller.consts import (
    SELF_TEST_INFORMATIONAL_TESTS,
    SELF_TEST_PREFLIGHT_READ,
    SELF_TEST_TITLES,
    self_test_abort_publisher,
    self_test_run_publisher,
)
from self_test_hub.interfaces.i_self_test_provider import ISelfTestProvider
from self_test_hub.models.self_test_row import BaseSelfTestRow

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher
from microdrop_utils.json_helpers import restore_nan_from_json_nulls

# Local imports.
from .consts import (
    CALIBRATION_TEST,
    CHANNELS_TEST,
    HISTORY_DEVICE_FOLDER,
    HTML_REPORT_SUFFIX,
    MARKDOWN_REPORT_SUFFIX,
    PLOT_DATA_KEYS,
    VOLTAGE_TEST,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# dropbot.self_test is imported inside the methods that need it: it is slow
# and loads matplotlib.pyplot, which only a received result should pay for.

#: Between the sections of the Markdown report.
REPORT_SECTION_RULE = "\n\n---\n\n"

#: A table of the driver's report: lines indented by eight or more.
INDENTED_TABLE_PATTERN = re.compile(r"(?:^ {8}.*(?:\n|\Z))+", re.MULTILINE)


@provides(ISelfTestProvider)
class DropbotSelfTestProvider(HasTraits):
    """The driver's self tests (``dropbot.self_test``)."""

    #: Publishes a DropbotSelfTestRunRequest to the DropBot backend.
    run_publisher = Instance(ValidatedTopicPublisher)

    #: Publishes a SelfTestAbortRequest to the DropBot backend.
    abort_publisher = Instance(ValidatedTopicPublisher)

    #: Asks the DropBot backend for a DropbotSelfTestPreflight.
    preflight_read_topic = Str(SELF_TEST_PREFLIGHT_READ)

    history_device_folder = Str(HISTORY_DEVICE_FOLDER)

    #: The driver's HTML report, the default, or the report the hub shows.
    report_formats = List(
        Tuple(Str, Str),
        [
            ("HTML report", f"*{HTML_REPORT_SUFFIX}"),
            ("Markdown", f"*{MARKDOWN_REPORT_SUFFIX}"),
        ],
    )

    #: The tests the driver has a plot for.
    plottable_tests = List(Str, list(PLOT_DATA_KEYS))

    def _run_publisher_default(self):
        return self_test_run_publisher

    def _abort_publisher_default(self):
        return self_test_abort_publisher

    def make_rows(self):
        return [
            BaseSelfTestRow(
                name=name,
                title=title,
                informational=name in SELF_TEST_INFORMATIONAL_TESTS,
            )
            for name, title in SELF_TEST_TITLES.items()
        ]

    def history_device_id(self, results):
        board = results.get("system_info", {}).get("control board")
        uuid = board.get("uuid") if isinstance(board, dict) else None

        return str(uuid) if uuid else ""

    def plot_view_labels(self, name):
        return {}

    def has_plot_views(self, name, result):
        return False

    def draw_figure(self, name, result, view):
        """The driver's plot on a Figure made here: left to itself, the
        driver would make a pyplot one that stays open."""

        if result.get("error") or not result.get(PLOT_DATA_KEYS[name]):
            return None

        from dropbot import self_test
        from matplotlib.figure import Figure

        figure = Figure(layout="constrained")

        if name == CHANNELS_TEST:
            self_test.plot_test_channels_results(result, axes=figure.subplots(2))

        elif name == VOLTAGE_TEST:
            self_test.plot_test_voltage_results(result, axis=figure.subplots())

        elif name == CALIBRATION_TEST:
            self_test.plot_test_on_board_feedback_calibration_results(
                result, axis=figure.subplots()
            )

        return figure

    def received_result(self, message):
        """The driver's result as its formatters expect it: NaN restored,
        and the message's error and timing folded back in where the backend
        left them out of the dict."""
        received = restore_nan_from_json_nulls(dict(message.result))
        message_fields = {
            "error": message.error,
            "duration": message.duration,
            "utc_timestamp": message.utc_timestamp,
        }

        for key, value in message_fields.items():
            if value not in (None, ""):
                received.setdefault(key, value)

        return received

    def format_report(self, results):
        """The driver's report section of each test, in the driver's order.
        Its ``generate_report`` is not used: it adds a YAML header, which a
        Markdown viewer shows as text, and one bad result fails it whole."""
        from dropbot import self_test

        return REPORT_SECTION_RULE.join(
            _format_section(self_test, name, results[name])
            for name in self_test.ALL_TESTS
            if name in results
        )

    def save_report(self, results, path):
        """The hub's Markdown for a .md name, else the driver's HTML report,
        which has no section for a test that ended in an error."""
        target = Path(path)

        if target.suffix.lower() == MARKDOWN_REPORT_SUFFIX:
            target.write_text(self.format_report(results), encoding="utf-8")

            return target, str(target)

        return _save_html_report(results, target)


def _format_section(self_test, name, result):
    """The Markdown of one test; an errored or unreadable result gets a
    section that says so."""
    title = SELF_TEST_TITLES.get(name, name)

    if result.get("error"):
        return f"# {title}\n\n - **Error**: {_one_line(result['error'])}"

    try:
        section = getattr(self_test, f"format_{name}_results")(result)

        return INDENTED_TABLE_PATTERN.sub(_fenced, section).strip()

    except Exception as exc:
        # The driver's formatters raise whatever an incomplete result causes;
        # the other tests' sections must survive it.
        logger.warning(f"{name}: report section failed to format", exc_info=True)

        return f"# {title}\n\n - **Report formatting failed**: {_one_line(repr(exc))}"


def _fenced(table):
    """The matched table as a fenced code block: Qt wraps the lines of an
    indented one, which breaks its columns."""
    return f"```\n{textwrap.dedent(table[0]).rstrip()}\n```\n"


def _save_html_report(results, target):
    from dropbot import self_test
    from matplotlib import pyplot

    # The driver takes any other suffix for the name of a folder to fill.
    chosen = target

    if target.suffix.lower() != HTML_REPORT_SUFFIX:
        target = target.with_name(f"{target.name}{HTML_REPORT_SUFFIX}")

    reported = {
        name: result for name, result in results.items() if not result.get("error")
    }

    # Only the requested path may be overwritten.
    if target != chosen and target.exists():
        raise FileExistsError(f"{target} already exists")

    open_figures = set(pyplot.get_fignums())

    try:
        self_test.generate_report(reported, str(target), force=True)

    finally:
        # The driver leaves its pyplot figures open.
        for number in set(pyplot.get_fignums()) - open_figures:
            pyplot.close(number)

    omitted = [
        SELF_TEST_TITLES.get(name, name) for name in results if name not in reported
    ]

    if omitted:
        return target, f"{target} (without the tests in error: {', '.join(omitted)})"

    return target, str(target)


def _one_line(text):
    """``text`` without line breaks, which would end its list item."""
    return " ".join(str(text).split())
