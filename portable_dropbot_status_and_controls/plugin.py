# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
from functools import partial

# Enthought library imports.
from envisage.ids import PREFERENCES_CATEGORIES, PREFERENCES_PANES
from traits.api import Bool, Instance, List, observe
from traits.observation.api import trait

# Microdrop package imports.
from portable_dropbot_controller.consts import start_device_monitoring_publisher
from template_status_and_controls.base_plugin import BaseStatusPlugin
from user_help_plugin.consts import TUTORIAL_ORDER_HARDWARE, TUTORIALS, TutorialEntry

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote

# Local imports.
from .consts import (
    ACTOR_TOPIC_DICT,
    PKG,
    PORTABLE_CAPTURE_TUTORIAL_HTML_PATH,
    PORTABLE_STATUS_TUTORIAL_HTML_PATH,
    PKG_name,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class PortableDropbotStatusAndControlsPlugin(BaseStatusPlugin):
    """Envisage plugin for Portable Dropbot status display, controls,
    and the motor panel."""

    id = PKG + ".plugin"
    name = f"{PKG_name} Plugin"

    preferences_panes = List(contributes_to=PREFERENCES_PANES)
    preferences_categories = List(contributes_to=PREFERENCES_CATEGORIES)
    tutorials = List(contributes_to=TUTORIALS)

    #: Magnet engage height replies, kept for the session and handed to
    #: every Portable DropBot Settings pane the preferences dialog builds.
    magnet_engage_model = Instance(
        "portable_dropbot_status_and_controls.models.magnet_engage_model."
        "MagnetEngageModel"
    )

    #: Feeds MAGNET_ENGAGE_UPDATED to magnet_engage_model; made in start().
    magnet_engage_message_handler = Instance(
        "portable_dropbot_status_and_controls.message_handlers."
        "magnet_engage_message_handler.PortableDropbotMagnetEngageMessageHandler"
    )

    #: True once the window is fullscreened and flick-scrolling: from
    #: application_initialized at launch, or from start() when started later.
    _window_set_up = Bool(False)

    def _tutorials_default(self):
        return [
            TutorialEntry(
                title="Portable DropBot Status & Controls Tutorial",
                path=PORTABLE_STATUS_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_HARDWARE + 10,
            ),
            TutorialEntry(
                title="Portable Fluorescence & PMT Capture Tutorial",
                path=PORTABLE_CAPTURE_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_HARDWARE + 15,
            ),
        ]

    def _magnet_engage_model_default(self):
        from .models.magnet_engage_model import MagnetEngageModel

        return MagnetEngageModel()

    def _get_dock_pane_class(self):
        from .dock_panes import PortableDropbotStatusAndControls

        return PortableDropbotStatusAndControls

    def _get_extra_dock_pane_classes(self):
        from .dock_panes import (
            PortableDropbotAdvancedControlsDockPane,
            # PortableDropbotCalibrationDockPane,
            PortableDropbotFluorescenceCaptureDockPane,
            PortableDropbotHeaterDockPane,
            PortableDropbotMotorsDockPane,
            PortableDropbotPmtCaptureDockPane,
        )

        return [
            PortableDropbotMotorsDockPane,
            # PortableDropbotCalibrationDockPane,
            PortableDropbotPmtCaptureDockPane,
            PortableDropbotFluorescenceCaptureDockPane,
            PortableDropbotHeaterDockPane,
            PortableDropbotAdvancedControlsDockPane,
        ]

    def _get_actor_topic_dict(self) -> dict:
        return ACTOR_TOPIC_DICT

    def _preferences_panes_default(self):
        from .preferences import PortableDropbotSettingsPreferencesPane

        return [
            partial(
                PortableDropbotSettingsPreferencesPane,
                magnet_engage=self.magnet_engage_model,
            )
        ]

    def _preferences_categories_default(self):
        from .preferences import portable_dropbot_tab

        return [portable_dropbot_tab]

    def _get_menu_additions(self) -> list:
        from pyface.action.schema.schema_addition import SchemaAddition

        from .menus import display_scale_group_factory

        return [
            SchemaAddition(
                factory=display_scale_group_factory,
                path="MenuBar/Tools",
            )
        ]

    def start(self):
        super().start()
        # An xrandr transform does not survive a reboot, so the
        # persisted interface scale is re-applied on every launch.
        from .controllers.display_scale_controller import apply_persisted_scale

        apply_persisted_scale()
        self._enable_long_press_right_click_on_rpi()

        from .message_handlers.magnet_engage_message_handler import (
            PortableDropbotMagnetEngageMessageHandler,
        )

        self.magnet_engage_message_handler = PortableDropbotMagnetEngageMessageHandler(
            model=self.magnet_engage_model
        )

        # Started after the launch (deferred or hot-loaded): the window is
        # already open and application_initialized will not fire again.
        self._set_up_window(self._open_window())

    def stop(self):
        if self.magnet_engage_message_handler is not None:
            self.magnet_engage_message_handler.teardown()
            self.magnet_engage_message_handler = None

        super().stop()

    @observe("application:application_initialized")
    def _on_application_initialized(self, event):
        self._ask_joined_backend_for_connection()

        # Wait for the window to be created
        if self.application.active_window is None:
            self.application.on_trait_change(self._on_window_created, "active_window")
            return

        self._set_up_window(self.application.active_window)

    @staticmethod
    def _ask_joined_backend_for_connection():
        """A frontend joined to a portable's running MicroDrop starts after
        that backend announced its connection and most of its state, which
        it sends only on a change: once all the panes' listeners are up, ask
        it for the connection and a full status snapshot."""

        if not is_joined_remote():
            return

        start_device_monitoring_publisher.publish({})
        logger.info("joined: requested status snapshot")

    def _on_window_created(self, window):
        """Called when the application window is created."""
        if window is None:
            return

        # Remove the observer since we don't need it anymore
        self.application.on_trait_change(
            self._on_window_created, "active_window", remove=True
        )
        self._set_up_window(window)

    def _open_window(self):
        """The application's open window, or None while the launch has not
        opened one yet."""
        window = getattr(self.application, "active_window", None)
        windows = getattr(self.application, "windows", None) or []

        if window is None and windows:
            window = windows[0]

        return window

    def _set_up_window(self, window):
        """Fullscreen the window and make its panes flick-scroll, once."""
        if window is None or self._window_set_up:
            return

        self._window_set_up = True
        self._go_fullscreen_on_rpi(window)
        self._enable_touch_flick_scrolling_on_rpi(window)

    @observe("application:active_window:dock_panes.items")
    def _flick_scroll_panes_mounted_later(self, event):
        """Panes mounted after the set-up — deferred plugins, or groups
        enabled from Manage Plugins — flick-scroll too. Grabbing a viewport
        again replaces its gesture, so re-grabbing every pane is safe."""
        if self._window_set_up:
            self._enable_touch_flick_scrolling_on_rpi(self.application.active_window)

    @observe(
        trait("application", notify=False)
        .trait("active_window", notify=False)
        .trait("dock_panes", notify=False)
        .list_items(notify=False)
        .trait("contents_built", optional=True)
    )
    def _flick_scroll_contents_built_later(self, event):
        """A pane built on its first show (``LazyContentDockPane``) has its
        scroll areas only from then on."""
        if self._window_set_up:
            self._enable_touch_flick_scrolling_on_rpi(self.application.active_window)

    @staticmethod
    def _go_fullscreen_on_rpi(window):
        """Kiosk mode: on the portable rig's touchscreen, fullscreen covers
        the taskbar and removes the title bar (no close/minimize buttons) so
        the instrument doesn't look like a desktop PC — File > Minimize and
        the sidebar's Exit button are then the only ways back to the desktop.
        Other platforms keep a normal, titled window."""
        from microdrop_utils.system_config import is_rpi

        if not is_rpi():
            return

        if window is None or window.control is None:
            return

        from pyface.api import GUI

        # Deferred so it runs after the window's layout/state restore.
        GUI.invoke_later(window.control.showFullScreen)

    @staticmethod
    def _enable_touch_flick_scrolling_on_rpi(window):
        """Finger-flick kinetic scrolling on every scrollable pane, so lists
        and trees scroll by dragging the content like a phone. The device
        canvas (a QGraphicsView) is excluded — drags there toggle electrodes
        and draw routes."""
        from microdrop_utils.system_config import is_rpi

        if not is_rpi():
            return

        if window is None or window.control is None:
            return

        from pyface.api import GUI
        from pyface.qt.QtWidgets import (
            QAbstractScrollArea,
            QGraphicsView,
            QScroller,
        )

        def grab_scrollers():
            for area in window.control.findChildren(QAbstractScrollArea):
                if isinstance(area, QGraphicsView):
                    continue
                QScroller.grabGesture(
                    area.viewport(), QScroller.ScrollerGestureType.TouchGesture
                )

        # Deferred so every dock pane's widgets exist first.
        GUI.invoke_later(grab_scrollers)

    @staticmethod
    def _enable_long_press_right_click_on_rpi():
        """The touchscreen has no right button — a long press held still
        posts the context-menu event a right click would."""
        from microdrop_utils.system_config import is_rpi

        if not is_rpi():
            return

        from pyface.qt.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return

        from microdrop_utils.touch_long_press import TouchLongPressRightClickFilter

        # Parented to the app so the filter outlives this call.
        app.installEventFilter(TouchLongPressRightClickFilter(app))
