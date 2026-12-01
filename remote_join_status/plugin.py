# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Enthought library imports.
from envisage.api import Plugin
from traits.api import Instance, List, observe
from traitsui.api import UI

# Microdrop package imports.
from microdrop_status_bar.consts import STATUS_BAR_ICONS
from remote_portal.preferences import saved_unlock_hold_s
from user_help_plugin.consts import TUTORIAL_ORDER_HARDWARE, TUTORIALS, TutorialEntry

# Microdrop utils imports.
from microdrop_utils.remote_join import joined_remote
from microdrop_utils.system_config import is_rpi

# Local imports.
from .consts import (
    PKG,
    REMOTE_JOIN_TUTORIAL_HTML_PATH,
    ROLE_CLIENT,
    ROLE_HOST,
    PKG_name,
)
from .controllers.join_status_controller import JoinStatusController
from .controllers.new_computers_controller import NewComputersController
from .models.remote_join_status import RemoteJoinStatus
from .views.details_view import show_details
from .views.input_lock_overlay import InputLockOverlayPresenter
from .views.status_icon_view import build_status_bar_icon

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class RemoteJoinStatusPlugin(Plugin):
    """Show a remote join in the status bar, and the portable's input lock.

    The role is decided at start. A frontend joined to a portable's running
    MicroDrop is the client: its icon always shows what was joined, and its
    dialog can lock the portable's own inputs. Any other frontend is the
    host: its icon shows only while a computer mirrors it, and while that
    computer locked its inputs an overlay keeps the local user out of the
    main window until it is unlocked there or held open on the overlay.
    The overlay's card can be minimized; while it is, a tap on the icon
    brings it back instead of opening the details. How long Unlock is held
    is a preference in remote_portal.ini, read at each press.

    The icon is built in ``start()``, as the battery icon is: the status-bar
    plugin places contributions made before its window exists once it does.
    The overlay goes on the main window at ``application_initialized``, or
    at once when the plugin is loaded into a running app.
    """

    #: The plugin unique identifier.
    id = PKG + ".plugin"

    #: The plugin name (suitable for displaying to the user).
    name = f"{PKG_name} Plugin"

    #: The remote-join icon while the plugin runs.
    status_bar_icons = List(contributes_to=STATUS_BAR_ICONS)

    #: Help > Tutorials: how to join a portable, so listed whatever the role.
    tutorials = List(contributes_to=TUTORIALS)

    #: Polls the keys into the model and runs the lock actions.
    controller = Instance(JoinStatusController)

    #: The contributed status-bar widget while the plugin runs.
    _icon = Instance("pyface.qt.QtWidgets.QWidget")

    #: The TraitsUI UI inside that widget while the plugin runs.
    _icon_ui = Instance(UI)

    #: The details dialog's UI once opened; its control is None once closed.
    _details_ui = Instance(UI)

    #: The input-lock overlay (host only).
    _overlay = Instance(InputLockOverlayPresenter)

    #: Runs the "Allow new computers to connect" switch (portable host only).
    _new_computers = Instance(NewComputersController)

    def start(self):
        """Decide the role, contribute the icon and start polling."""
        joined = joined_remote()
        model = RemoteJoinStatus(role=ROLE_HOST if joined is None else ROLE_CLIENT)

        if joined is not None:
            model.joined = joined

        model.enrollment.supported = model.role == ROLE_HOST and is_rpi()
        self.controller = JoinStatusController(model=model)

        if model.enrollment.supported:
            self._new_computers = NewComputersController(model=model.enrollment)

        self._icon, self._icon_ui = build_status_bar_icon(
            model, on_click=self._show_details
        )
        self.status_bar_icons.append(self._icon)
        self._log_icon_registered(model)

        if model.role == ROLE_HOST:
            self._overlay = InputLockOverlayPresenter(
                model=model,
                on_unlock=self.controller.override_lock,
                read_unlock_hold_s=saved_unlock_hold_s,
                restore_widget=self._icon,
            )
            self._put_overlay_on_window()

        self.controller.start()

        if self._new_computers is not None:
            self._new_computers.start()

    def stop(self):
        """Stop polling, releasing this computer's input lock, and withdraw
        the icon, its dialog and the overlay (hot unload). An open window
        for new computers closes on its own timer."""
        self.controller.stop()

        if self._new_computers is not None:
            self._new_computers.stop()
            self._new_computers = None

        if self._overlay is not None:
            self._overlay.dispose()
            self._overlay = None

        if self._details_ui is not None and self._details_ui.control is not None:
            # The dialog is a child of the icon, which the window may
            # already have deleted at app exit.
            try:
                self._details_ui.dispose()
            except RuntimeError as e:
                logger.debug(f"Remote-join dialog already deleted: {e}")

        self._details_ui = None

        if self._icon_ui is not None:
            self.status_bar_icons.remove(self._icon)

            # At app exit the window may already have deleted the widget.
            try:
                self._icon_ui.dispose()
            except RuntimeError as e:
                logger.debug(f"Remote-join icon already deleted: {e}")

            self._icon = None
            self._icon_ui = None

    @observe("application:application_initialized")
    def _on_application_initialized(self, event):
        self._put_overlay_on_window()

    def _put_overlay_on_window(self):
        """Give the overlay the main window, once there is one."""

        if self._overlay is None:
            return

        windows = self.application.windows
        window = self.application.active_window or (windows[0] if windows else None)

        if window is None or window.control is None:
            return

        self._overlay.window = window.control

    def _log_icon_registered(self, model):
        if model.role == ROLE_CLIENT:
            reason = f"joined {model.joined.name} ({model.joined.host})"

        elif model.enrollment.supported:
            reason = "not joined; shows to allow new computers to connect"

        else:
            reason = "not joined; shows once a computer mirrors this portable"

        logger.info(
            f"Remote join icon registered: role {model.role}, shown "
            f"{model.visible}, {reason}"
        )

    def _show_details(self):
        """Open the details dialog at the icon, or raise the open one."""

        # The switch may have been changed outside MicroDrop meanwhile.
        if self._new_computers is not None:
            self._new_computers.refresh()

        self._details_ui = show_details(
            self.controller.model, self._icon, self._details_ui
        )

    def _tutorials_default(self):
        return [
            TutorialEntry(
                title="Control a Portable DropBot from your computer",
                path=REMOTE_JOIN_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_HARDWARE + 10,
            ),
        ]
