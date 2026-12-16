# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""What a run produced on the frontend: the received results, the report
regenerated from them, its saved copy, and the figures."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import Dict, HasTraits, Instance, List, Property, Str

# Local imports.
from ..interfaces.i_self_test_provider import ISelfTestProvider
from .plot_model import BaseSelfTestPlot

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class BaseSelfTestRunOutputs(HasTraits):
    """Qt-free run outputs. Every report is regenerated locally from the
    inline results, so a remote frontend needs no backend files."""

    #: Formats and saves the reports and draws the figures.
    provider = Instance(ISelfTestProvider)

    #: Received results by test name: the vendor dicts, NaN restored.
    results = Dict(Str, Dict)

    #: The Markdown report of ``results``, prepared for a Markdown viewer.
    report_markdown = Str()

    #: What the report view shows. A device that shows more than the report
    #: overrides it.
    display_markdown = Property(Str, observe="report_markdown")

    #: Where the last report was saved, or why that failed.
    report_status = Str()

    #: Figures of the plottable tests that have one, in the provider's order.
    plots = List(Instance(BaseSelfTestPlot))

    #: The figure tab shown; follows the newest result.
    selected_plot = Instance(BaseSelfTestPlot)

    def _get_display_markdown(self):
        return self.report_markdown

    def clear(self):
        self.results = {}
        self.plots = []
        self.report_markdown = ""
        self.report_status = ""

    def add_result(self, result):
        """Keep a SelfTestResult and update the report and its figure."""
        received = self._received_result(result)
        self.results = {**self.results, result.name: received}

        self._regenerate_report()
        self._show_plot(result.name, result.title, received)

    def save_report(self, path):
        """Write the report to ``path``, in the format the provider gives
        its suffix, then whatever the device appends."""
        target = Path(path)

        try:
            target, saved = self.provider.save_report(self.results, target)
            self._append_to_report(target)

        except Exception as exc:
            # OSError, or a vendor formatter bug: report it, keep the panel.
            logger.error(f"Saving the self-test report to {target} failed: {exc!r}")
            self.report_status = f"Save FAILED: {exc}"

            return

        self.report_status = f"Saved to {saved}"
        logger.info(f"Self-test report saved to {saved}")

    def _append_to_report(self, path):
        """Add the device's own sections to the report just saved at
        ``path``; none by default."""

    def _make_plot(self, name, title):
        """A new figure model of test ``name``; a device may use its own
        BaseSelfTestPlot subclass."""
        return BaseSelfTestPlot(provider=self.provider, name=name, title=title)

    def _received_result(self, result):
        """The vendor result as the vendor's formatters expect it: restored
        by the provider, and the message's error / timing fields folded back
        in where the backend left them out of the dict."""
        received = self.provider.restore_result(result.name, dict(result.result))

        message_fields = {
            "error": result.error,
            "cancelled": result.cancelled,
            "restore_errors": result.restore_errors,
            "duration": result.duration,
            "utc_timestamp": result.utc_timestamp,
        }

        for key, value in message_fields.items():
            if value not in (None, "", False, []):
                received.setdefault(key, value)

        return received

    def _regenerate_report(self):
        try:
            report = self.provider.format_report(self.results)

        except Exception as exc:
            # A vendor formatter bug must not lose the run: show it instead.
            logger.warning("Self-test report formatting failed", exc_info=True)
            report = f"Report formatting failed: `{exc!r}`"

        self.report_markdown = report

    def _show_plot(self, name, title, result):
        order = list(self.provider.plottable_tests)

        if name not in order:
            return

        plot = next((p for p in self.plots if p.name == name), None)

        if plot is None:
            plot = self._make_plot(name, title)

        plot.result = result
        others = [p for p in self.plots if p is not plot]

        if plot.figure is None and not plot.plot_error:
            self.plots = others

            return

        self.plots = sorted([*others, plot], key=lambda p: order.index(p.name))
        self.selected_plot = plot
