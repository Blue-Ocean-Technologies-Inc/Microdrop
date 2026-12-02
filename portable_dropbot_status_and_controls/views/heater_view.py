# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Heater pane: two identical slim cards, Main on top and Aux below,
each a heater's name, live reading, target field and preset grid. Clicking
a card's body toggles that heater, the only on/off control."""

# Enthought library imports.
from traitsui.api import InstanceEditor, Spring, UItem, VGroup, View

# Local imports.
from .heater_card import HeaterCardView


def _card(heater_name):
    return UItem(
        heater_name, style="custom", editor=InstanceEditor(view=HeaterCardView)
    )


HeaterView = View(
    VGroup(
        _card("main"),
        _card("aux"),
        # Keeps the cards hugging the top however tall the pane is.
        Spring(),
        enabled_when="connected",
    ),
    resizable=True,
    scrollable=True,
)
