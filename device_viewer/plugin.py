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
from pathlib import Path

# Enthought library imports.
from envisage.api import (
    PREFERENCES_CATEGORIES,
    PREFERENCES_PANES,
    TASK_EXTENSIONS,
    ExtensionPoint,
    Plugin,
)
from envisage.ui.tasks.api import TaskExtension
from pyface.action.schema.schema_addition import SchemaAddition
from traits.api import Callable, Instance, List, Str, on_trait_change

# Microdrop package imports.
from message_router.consts import ACTOR_TOPIC_ROUTES
from microdrop_application.consts import FILE_MENU_SUBMENUS_GROUP_ID
from microdrop_application.consts import PKG as microdrop_application_PKG
from microdrop_status_bar.consts import STATUS_BAR_ICONS
from notifications.consts import NOTIFICATION_CATEGORIES
from user_help_plugin.consts import TUTORIAL_ORDER_DEVICE, TUTORIALS, TutorialEntry

# Local imports.
from .consts import (
    ACTOR_TOPIC_DICT,
    CAMERA_ALIGNMENT_TUTORIAL_HTML_PATH,
    CAMERA_FRAME_TAPS,
    CAMERA_SOURCES,
    DEVICE_FILES_TUTORIAL_HTML_PATH,
    DEVICE_VIEWER_BASICS_TUTORIAL_HTML_PATH,
    DEVICE_VIEWER_LAYERS,
    NOTIFICATION_CATEGORY_SPECS,
    PKG,
    RECORDING_VIEWER_TUTORIAL_HTML_PATH,
    ZONES_TUTORIAL_HTML_PATH,
    PKG_name,
)
from .recording_viewer_consts import (
    RECORDING_VIEWER_ACTOR_TOPIC_DICT,
    RECORDING_VIEWER_DOCK_PANE_ID,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class DeviceViewerPlugin(Plugin):
    """The device viewer: its dock panes, preferences, and extension points."""

    #### 'IPlugin' interface ##################################################

    # The plugin's unique identifier.
    id = PKG

    # The plugin's name (suitable for displaying to the user).
    name = PKG_name + " Plugin"

    #### Contributions to extension points made by this plugin ################
    # This plugin contributes some actors that can be called using certain routing keys.
    actor_topic_routing = List(
        [ACTOR_TOPIC_DICT, RECORDING_VIEWER_ACTOR_TOPIC_DICT],
        contributes_to=ACTOR_TOPIC_ROUTES,
    )

    #: Hands SHOW_RECORDING to the Recording Viewer; made in start().
    recording_viewer_message_handler = Instance(
        "device_viewer.controllers.recording_viewer_message_handler."
        "RecordingViewerMessageHandler"
    )

    #: The device viewer's kinds of notification.
    notification_categories = List(
        NOTIFICATION_CATEGORY_SPECS, contributes_to=NOTIFICATION_CATEGORIES
    )

    task_id_to_contribute_view = Str(default_value=f"{microdrop_application_PKG}.task")

    contributed_task_extensions = List(contributes_to=TASK_EXTENSIONS)

    preferences_panes = List(contributes_to=PREFERENCES_PANES)
    preferences_categories = List(contributes_to=PREFERENCES_CATEGORIES)

    #: Status-bar widgets contributed at runtime: the device-viewer dock
    #: pane extends this list (the recording icon); the
    #: microdrop_status_bar plugin places, spaces, and removes them.
    status_bar_icons = List(contributes_to=STATUS_BAR_ICONS)

    #: Extra camera sources (e.g. the fluorescence plugin's ASI cameras):
    #: zero-arg provider factories, rendered through the same video layer
    #: as QtMultimedia cameras. See consts.CAMERA_SOURCES for the contract.
    camera_sources = ExtensionPoint(
        List,
        id=CAMERA_SOURCES,
        desc="Zero-arg factories returning camera-source providers for the "
        "device viewer's video layer",
    )

    #: Consumers of the camera panel's live frames (e.g. the remote camera
    #: stream): zero-arg factories returning a tap. See
    #: consts.CAMERA_FRAME_TAPS for the contract.
    camera_frame_taps = ExtensionPoint(
        List(Callable),
        id=CAMERA_FRAME_TAPS,
        desc="Zero-arg factories returning taps offered the camera panel's live frames",
    )

    #: Device viewer layers (#650): zero-arg factories returning an
    #: IDeviceViewerLayer, contributed by sibling plugins with
    #: ``List(contributes_to=DEVICE_VIEWER_LAYERS)``. The live pane builds
    #: one layer per factory and follows plugins loaded or unloaded later.
    layers = ExtensionPoint(
        List(Callable),
        id=DEVICE_VIEWER_LAYERS,
        desc="Zero-arg factories returning the IDeviceViewerLayer instances "
        "mounted on the device viewer pane",
    )

    def start(self):
        """Move legacy gamepad settings, then follow layer contributions."""
        super().start()

        # Before any pane, or the gamepad plugin's layer, reads a node.
        from .preferences import migrate_gamepad_preferences

        migrate_gamepad_preferences(self.application.preferences)

        # Opt-in, and only possible once attached to the application: the
        # ``_items`` handler below fires only after this connects it.
        self.connect_extension_point_traits()

        # The registry reports changes only to extension points it has
        # already resolved, so resolve this one now.
        logger.debug(f"Device viewer layers contributed at start: {len(self.layers)}")

        # Here, not with the pane: SHOW_RECORDING's route is registered at
        # launch, and the pane may be closed and its contents unbuilt.
        from .controllers.recording_viewer_message_handler import (
            RecordingViewerMessageHandler,
        )

        self.recording_viewer_message_handler = RecordingViewerMessageHandler(
            show_recording=self._show_recording
        )

    def stop(self):
        """Release the Recording Viewer's listener, so a restart can
        register it anew."""

        if self.recording_viewer_message_handler is not None:
            self.recording_viewer_message_handler.teardown()
            self.recording_viewer_message_handler = None

        super().stop()

    def _show_recording(self, path):
        """Play the recording at ``path`` in the Recording Viewer pane, raised
        where it is or popped out when closed (SHOW_RECORDING)."""
        from microdrop_utils.dock_pane_presenting import (
            live_dock_pane,
            present_dock_pane,
        )

        if not Path(path).is_file():
            logger.warning(f"File not found: {path}")

            return

        pane = live_dock_pane(self.application, RECORDING_VIEWER_DOCK_PANE_ID)

        if pane is None:
            logger.warning(f"No Recording Viewer pane to show {path} in")

            return

        present_dock_pane(pane, then=lambda: pane.show_recording(path))

    @on_trait_change("layers_items")
    def _on_layers_changed(self, event):
        """A plugin contributing layers was loaded or unloaded at runtime.

        The synthetic ``_items`` event needs ``on_trait_change``: observe()
        rejects the name, as no such trait exists. A pane not built yet
        reads the current contributions when it is.
        """
        logger.info(
            f"Device viewer layers changed: +{len(event.added)} -{len(event.removed)}"
        )

        pane = self._live_dock_pane()

        if pane is not None and pane.layer_host is not None:
            pane.layer_host.apply_change(added=event.added, removed=event.removed)

    def _live_dock_pane(self):
        """Return the mounted device viewer pane, or None."""
        from microdrop_utils.dock_pane_presenting import live_dock_pane

        return live_dock_pane(self.application, PKG + ".dock_pane")

    ###########################################################################
    # Protected interface.
    ###########################################################################

    def _preferences_panes_default(self):
        from .preferences import (
            DeviceViewerAdvancedPreferencesPane,
            DeviceViewerPreferencesPane,
        )
        from .views.camera_control_view.preferences import CameraPreferencesPane

        return [
            DeviceViewerPreferencesPane,
            CameraPreferencesPane,
            DeviceViewerAdvancedPreferencesPane,
        ]

    def _preferences_categories_default(self):
        from .preferences import device_viewer_tab
        from .views.camera_control_view.preferences import video_settings_tab

        return [device_viewer_tab, video_settings_tab]

    def _contributed_task_extensions_default(self):
        from pluggable_protocol_tree.consts import PROTOCOL_MENU_ID

        from .menus import tools_menu_factory
        from .views.device_view_dock_pane import DeviceViewerDockPane
        from .views.live_histogram.dock_pane import LiveHistogramDockPane
        from .views.video_viewer.dock_pane import VideoViewerDockPane

        return [
            TaskExtension(
                task_id=self.task_id_to_contribute_view,
                dock_pane_factories=[
                    DeviceViewerDockPane,
                    VideoViewerDockPane,
                    LiveHistogramDockPane,
                ],
                actions=[
                    SchemaAddition(
                        factory=tools_menu_factory,
                        path=f"MenuBar/File/{FILE_MENU_SUBMENUS_GROUP_ID}",
                        after=PROTOCOL_MENU_ID,
                    ),
                ],
            )
        ]

    #: Help > Tutorials entries for this plugin's panes.
    tutorials = List(contributes_to=TUTORIALS)

    def _tutorials_default(self):
        return [
            TutorialEntry(
                title="Device Viewer Tutorial",
                path=DEVICE_VIEWER_BASICS_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_DEVICE,
            ),
            TutorialEntry(
                title="Device Files, Channels & Connections Tutorial",
                path=DEVICE_FILES_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_DEVICE + 5,
            ),
            TutorialEntry(
                title="Camera & Alignment Tutorial",
                path=CAMERA_ALIGNMENT_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_DEVICE + 10,
            ),
            TutorialEntry(
                title="Recording Viewer Tutorial",
                path=RECORDING_VIEWER_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_DEVICE + 15,
            ),
            TutorialEntry(
                title="Zones Tutorial",
                path=ZONES_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_DEVICE + 20,
            ),
        ]
