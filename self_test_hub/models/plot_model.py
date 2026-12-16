# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The figure of one plottable self-test, drawn from its received result
by the device's provider."""

# Enthought library imports.
from traits.api import Bool, Dict, HasTraits, Instance, Property, Str, observe

# Local imports.
from ..interfaces.i_self_test_provider import ISelfTestProvider

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class BaseSelfTestPlot(HasTraits):
    """Qt-free figure state: a pyplot-free matplotlib Figure that the view
    puts on a canvas. Each redraw makes a new Figure."""

    #: Draws the figure and names its views; must be set before ``result``.
    provider = Instance(ISelfTestProvider)

    #: The test's name in the device's catalogue.
    name = Str()

    #: The tab label.
    title = Str()

    #: The received result, as the provider shaped it, to draw from.
    result = Dict()

    #: Figure view choices of this test as EnumEditor values; empty when it
    #: has a single figure.
    view_labels = Dict(Str, Str)

    #: The chosen figure view; empty when the test has a single figure.
    view = Str()

    #: The result carries the data of the alternative views.
    has_views = Property(Bool, observe="result")

    #: The drawn figure; None when the result has none (e.g. an error).
    figure = Instance("matplotlib.figure.Figure")

    #: Why the figure failed to draw.
    plot_error = Str()

    def _view_labels_default(self):
        return self.provider.plot_view_labels(self.name)

    def _view_default(self):
        return next(iter(self.view_labels), "")

    def _get_has_views(self):
        return self.provider.has_plot_views(self.name, self.result)

    @observe("result, view")
    def _redraw(self, event):
        if not self.result:
            return

        view = self.view if self.has_views else self._view_default()

        try:
            self.figure = self.provider.draw_figure(self.name, self.result, view)

        except Exception as exc:
            # A malformed result must not break the panel: say why instead.
            logger.warning(f"{self.name}: figure failed to draw", exc_info=True)
            self.figure = None
            self.plot_error = f"plot failed: {exc!r}"

            return

        self.plot_error = ""
