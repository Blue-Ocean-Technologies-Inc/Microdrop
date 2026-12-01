# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Open the remote portal before the application exists.

Light imports only — traits, TraitsUI, pyface and Qt; the SSH steps import
paramiko when they first run — so the portal can open right after the
source update step, before the splash and the plugin imports.
"""

# Standard library imports.
import sys

# Enthought library imports.
from pyface.qt import QtWidgets

# Local imports.
from .controller import PortalController
from .models import PortalModel
from .preferences import remote_portal_preferences
from .store import ConnectionStore
from .views import portal_view

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def default_portal_controller():
    """Return the portal on the saved connections and preferences."""
    store = ConnectionStore()
    preferences = remote_portal_preferences()
    model = PortalModel(
        connections=store.load(), show_at_startup=preferences.show_at_startup
    )

    return PortalController(model=model, store=store, preferences=preferences)


def run_portal(controller=None):
    """Show the portal modally and return the user's LaunchChoice.

    Creates the QApplication, or reuses one that exists. Closing the window
    without a choice returns a quit choice.

    Parameters
    ----------
    controller : PortalController, optional
        The portal to show; the saved connections and preferences when
        omitted.
    """

    if controller is None:
        controller = default_portal_controller()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)

    # No application event loop runs yet; closing the portal, the only
    # window, must not queue a quit for the one that starts later.
    quit_on_last_window_closed = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)

    try:
        controller.edit_traits(view=portal_view, kind="livemodal")

    finally:
        app.setQuitOnLastWindowClosed(quit_on_last_window_closed)

    choice = controller.model.choice
    logger.info(f"Remote portal choice: {choice.kind}")

    return choice
