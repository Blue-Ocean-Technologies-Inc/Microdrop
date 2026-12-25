# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The status model's searching flag follows the connection, whichever of the
connected and searching signals is handled first."""

# Microdrop package imports.
from template_status_and_controls.base_model import BaseStatusModel


def test_connecting_ends_the_search():
    model = BaseStatusModel(searching=True)

    model.connected = True

    assert not model.searching


def test_search_ended_before_connected_stays_ended():
    model = BaseStatusModel(searching=False)

    model.connected = True

    assert not model.searching


def test_losing_the_connection_restarts_the_search():
    model = BaseStatusModel(connected=True)

    model.connected = False

    assert model.searching
