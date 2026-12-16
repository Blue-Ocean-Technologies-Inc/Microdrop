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
by the vendor's own plot code."""

# Microdrop package imports.
from self_test_hub.models.plot_model import BaseSelfTestPlot

# Local imports.
from ..services.self_test_provider import PortableSelfTestProvider


class SelfTestPlot(BaseSelfTestPlot):
    """The figure of a vendor test."""

    def _provider_default(self):
        return PortableSelfTestProvider()
