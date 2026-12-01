# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portable's "Allow new computers to connect" group of the details.

While the switch is on it shows the countdown and what the joining computer
asks the user to check: this portable's address and its SSH host-key
fingerprints, as the Confirm Host Key dialog shows them.

Runs standalone against just the model:
``NewComputerEnrollment().edit_traits(view=NewComputersView)``.
"""

# Enthought library imports.
from traitsui.api import Item, VGroup, View

NewComputersView = View(
    VGroup(
        Item(
            "allowed",
            label="Allow new computers to connect",
            enabled_when="can_toggle",
        ),
        Item("hint", show_label=False, style="readonly", visible_when="hint"),
        Item(
            "countdown_text",
            show_label=False,
            style="readonly",
            visible_when="enabled",
        ),
        Item("address_text", label="Address", style="readonly", visible_when="enabled"),
        Item(
            "host_key_text",
            label="Host key",
            style="readonly",
            visible_when="enabled",
        ),
        Item("error", label="Error", style="readonly", visible_when="error"),
        show_border=True,
        label="New computers",
    ),
)
