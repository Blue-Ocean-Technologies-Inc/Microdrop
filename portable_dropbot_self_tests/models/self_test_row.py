# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""One row of the self-test hub's test table."""

# Enthought library imports.
from traits.api import Str

# Microdrop package imports.
from self_test_hub.models.self_test_row import BaseSelfTestRow


class SelfTestRow(BaseSelfTestRow):
    """A test of the vendor catalogue, with the pads position it needs."""

    #: Where the run puts the pogo pads for this test.
    pads = Str()
