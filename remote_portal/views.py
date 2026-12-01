# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portal window and its add-connection dialog: one card per saved
portable DropBot, the local launch, and the startup toggle.

Each view stands alone against its model, e.g.
``PortalModel(connections=[...]).edit_traits(view=portal_view)``.
"""

# Enthought library imports.
from traitsui.api import (
    CancelButton,
    HGroup,
    InstanceEditor,
    Item,
    ListEditor,
    UItem,
    VGroup,
    View,
    spring,
)

# Local imports.
from .consts import ADD_CONNECTION_TITLE, PORTAL_TITLE

card_view = View(
    VGroup(
        UItem("name", style="readonly"),
        Item("address_text", style="readonly", label="Host"),
        Item("last_used_text", style="readonly", label="Last used"),
        UItem("status", style="readonly", visible_when="status"),
        HGroup(
            UItem(
                "connect_button",
                enabled_when="not checking",
                tooltip="Join the MicroDrop running on this portable DropBot",
            ),
            spring,
            UItem(
                "remove_button",
                enabled_when="not checking",
                tooltip="Forget this connection and delete its key",
            ),
        ),
        show_border=True,
    ),
)

portal_view = View(
    VGroup(
        UItem(
            "connections",
            editor=ListEditor(
                style="custom",
                editor=InstanceEditor(view=card_view),
                mutable=False,
                columns=2,
            ),
        ),
        UItem("status_message", style="readonly"),
        HGroup(
            UItem(
                "local_button",
                enabled_when="not busy",
                tooltip="Run MicroDrop on this computer, as without the portal",
            ),
            UItem(
                "add_button",
                enabled_when="not busy",
                tooltip="Save a portable DropBot to drive from here",
            ),
            spring,
            Item(
                "show_at_startup",
                label="Show at startup",
                tooltip="Open this window every time MicroDrop starts",
            ),
        ),
    ),
    title=PORTAL_TITLE,
    resizable=True,
    width=640,
    height=420,
)

add_connection_view = View(
    VGroup(
        Item("name"),
        Item("host"),
        Item("port"),
        Item("username"),
        Item(
            "key_file",
            label="Existing key file",
            tooltip="Optional: a private key that already logs in to the Pi. "
            "Leave empty to try every key in ~/.ssh.",
        ),
        Item("password", visible_when="needs_password"),
        UItem("status", style="readonly"),
        HGroup(
            spring,
            UItem(
                "retry_keys_button",
                visible_when="needs_password",
                tooltip="Log in with ssh-agent's or ~/.ssh's keys again, e.g. "
                "after ssh-add",
            ),
            UItem("add_button", enabled_when="can_add"),
        ),
        enabled_when="not busy",
    ),
    title=ADD_CONNECTION_TITLE,
    buttons=[CancelButton],
    resizable=True,
    width=420,
)
