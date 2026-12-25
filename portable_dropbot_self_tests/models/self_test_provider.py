# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Portable DropBot's self tests for the shared hub, from the vendor's
own catalogue, plot and report code."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import HasTraits, Instance, List, Str, Tuple, provides

# Microdrop package imports.
from self_test_hub.interfaces.i_self_test_provider import ISelfTestProvider

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher
from microdrop_utils.json_helpers import restore_nan_from_json_nulls

# Local imports.
from ..consts import (
    SELF_TEST_PREFLIGHT_READ,
    self_test_abort_publisher,
    self_test_run_publisher,
)
from .consts import (
    CALIBRATION_TEST,
    CHANNELS_TEST,
    DEFAULT_PLOT_VIEW,
    HISTORY_DEVICE_FOLDER,
    INFO_TESTS,
    MARKDOWN_REPORT_SUFFIXES,
    PADS_LABELS,
    PLOT_VIEW_LABELS,
)
from .self_test_row import SelfTestRow

# The vendor module (``dropbot_portable.self_test``) is imported inside the
# methods that need it: it loads its service module on import, which only an
# opened hub should pay for.


@provides(ISelfTestProvider)
class PortableSelfTestProvider(HasTraits):
    """The vendor's self tests (``dropbot_portable.self_test``)."""

    #: Publishes a SelfTestRunRequest to the portable backend.
    run_publisher = Instance(ValidatedTopicPublisher)

    #: Publishes a SelfTestAbortRequest to the portable backend.
    abort_publisher = Instance(ValidatedTopicPublisher)

    #: Asks the portable backend for a SelfTestPreflight.
    preflight_read_topic = Str(SELF_TEST_PREFLIGHT_READ)

    history_device_folder = Str(HISTORY_DEVICE_FOLDER)

    #: The vendor's two reports; HTML, the default, has the raw data beside it.
    report_formats = List(
        Tuple(Str, Str),
        [("HTML report + raw data", "*.html"), ("Markdown", "*.md")],
    )

    #: The vendor's PLOTTABLE_TESTS.
    plottable_tests = List(Str)

    def _run_publisher_default(self):
        return self_test_run_publisher

    def _abort_publisher_default(self):
        return self_test_abort_publisher

    def _plottable_tests_default(self):
        from dropbot_portable import self_test

        return list(self_test.PLOTTABLE_TESTS)

    def make_rows(self):
        """One row per vendor test, in the vendor tab's order: ``ALL_TESTS``,
        then the health tests."""
        from dropbot_portable import self_test

        return [
            SelfTestRow(
                name=name,
                title=self_test.test_title(name),
                informational=name in INFO_TESTS,
                pads=self.pads_label(name),
            )
            for name in self_test.ALL_TESTS + self_test.HEALTH_TESTS
        ]

    def pads_label(self, name, moves=False):
        """Where a run puts the pads for test ``name``; ``moves`` is the motor
        test's switch, with which it wants them up."""
        from dropbot_portable import self_test

        need = self_test.TEST_PADS.get(name, self_test.PADS_ANY)

        if moves:
            need = self_test.TEST_PADS_MOVES.get(name, need)

        return PADS_LABELS[need]

    def history_device_id(self, results):
        board = results.get("system_info", {}).get("signal board")
        uuid = board.get("uuid") if isinstance(board, dict) else None

        return str(uuid) if uuid else ""

    def plot_view_labels(self, name):
        return PLOT_VIEW_LABELS.get(name, {})

    def has_plot_views(self, name, result):
        if name == CHANNELS_TEST:
            return result.get("c_corrected_pf") is not None

        if name == CALIBRATION_TEST:
            return bool(result.get("matrix"))

        return False

    def draw_figure(self, name, result, view):
        from dropbot_portable import self_test

        return self_test.draw_test_figure(name, result, view=view or DEFAULT_PLOT_VIEW)

    def received_result(self, message):
        """The vendor result as the vendor's formatters expect it: NaN
        restored, and the message's error / timing fields folded back in
        where the backend left them out of the dict. The health tests
        record a missing reading as None, never NaN (e.g. a dead sensor in
        test_heaters' ``sensors``), so their nulls stay None."""
        from dropbot_portable import self_test

        received = dict(message.result)

        if message.name not in self_test.HEALTH_TESTS:
            received = restore_nan_from_json_nulls(received)

        message_fields = {
            "error": message.error,
            "cancelled": message.cancelled,
            "restore_errors": message.restore_errors,
            "duration": message.duration,
            "utc_timestamp": message.utc_timestamp,
        }

        for key, value in message_fields.items():
            if value not in (None, "", False, []):
                received.setdefault(key, value)

        return received

    def format_report(self, results):
        from dropbot_portable import self_test

        report = self_test.generate_report(results) or ""

        return self_test.report_markdown_for_display(report)

    def save_report(self, results, path):
        """Markdown (figures beside it) for a Markdown suffix, else the
        self-contained HTML report with one raw-data JSON per plottable test
        beside it."""
        from dropbot_portable import self_test

        target = Path(path)

        if target.suffix.lower() in MARKDOWN_REPORT_SUFFIXES:
            target = self_test.generate_markdown_report(results, target)

            return target, f"{target} (+ figures in {target.stem}_figures/)"

        target = self_test.generate_html_report(results, target, force=True)

        return target, str(target)
