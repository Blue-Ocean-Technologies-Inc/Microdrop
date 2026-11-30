# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The details dialog the remote-join icon opens when clicked.

A live view, so the open dialog follows every poll. On the portable it
says who mirrors it and whether its inputs are locked; on a joined
computer what was joined, and it carries the "Lock portable inputs"
toggle.

Runs standalone against just the model:
``RemoteJoinStatus(role="client").edit_traits(view=ClientDetailsView)``.
"""

# Enthought library imports.
from traitsui.api import Item, OKButton, VGroup, View

# Local imports.
from ..consts import DETAILS_TITLE, ROLE_HOST


def _readonly(name, label):
    return Item(name, label=label, style="readonly")


HostDetailsView = View(
    VGroup(
        _readonly("lease_text", "Mirrored by"),
        _readonly("lease_since_text", "Since"),
        _readonly("lock_text", "Inputs"),
        Item("error", label="Status", style="readonly", visible_when="error"),
        show_border=True,
        label="Mirrored from another computer",
    ),
    title=DETAILS_TITLE,
    kind="live",
    resizable=True,
    buttons=[OKButton],
)

ClientDetailsView = View(
    VGroup(
        _readonly("pi_text", "Portable"),
        _readonly("versions_text", "MicroDrop"),
        _readonly("tunnel_text", "Tunnel"),
        _readonly("connected_since_text", "Connected"),
        _readonly("lease_text", "Join lease"),
        show_border=True,
        label="Joined portable",
    ),
    VGroup(
        Item("lock_inputs", label="Lock portable inputs"),
        Item(
            "lock_notice",
            show_label=False,
            style="readonly",
            visible_when="lock_notice",
        ),
        _readonly("lock_text", "Lock"),
        show_border=True,
        label="Portable's own inputs",
    ),
    Item("error", label="Status", style="readonly", visible_when="error"),
    title=DETAILS_TITLE,
    kind="live",
    resizable=True,
    buttons=[OKButton],
)


def show_details(model, parent, details_ui=None):
    """Open the details dialog of ``model``'s role over ``parent``.

    Pass the UI a previous call returned as ``details_ui``: while that
    dialog is still open it is raised and returned instead of stacking a
    second one.

    Returns
    -------
    UI
        The open dialog's TraitsUI UI.
    """

    if details_ui is not None and details_ui.control is not None:
        details_ui.control.raise_()

        return details_ui

    view = HostDetailsView if model.role == ROLE_HOST else ClientDetailsView

    return model.edit_traits(view=view, parent=parent, kind="live")
