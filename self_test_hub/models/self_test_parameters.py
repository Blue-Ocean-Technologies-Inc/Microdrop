# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The self-test parameters the operator can set; none by default."""

# Enthought library imports.
from traits.api import HasTraits


class BaseSelfTestParameters(HasTraits):
    """Qt-free parameters of a device's tests. A device with settable ones
    adds them as traits and overrides ``test_kwargs``."""

    def test_kwargs(self, tests):
        """The parameters of ``tests`` as a run request's test_kwargs."""
        return {}
