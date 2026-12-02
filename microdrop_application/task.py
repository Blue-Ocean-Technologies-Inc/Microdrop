# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Third-party imports.
import dramatiq

# Enthought library imports.
from pyface.api import GUI
from pyface.tasks.action.api import (
    DockPaneToggleGroup,
    SchemaAddition,
    SGroup,
    SMenu,
    SMenuBar,
    TaskToggleGroup,
)
from pyface.tasks.api import PaneItem, Task, TaskLayout, VSplitter
from traits.api import Instance, observe, provides

# Microdrop package imports.
from dropbot_controller.consts import ShortsDetectedSignal
from electrode_controller.consts import disabled_channels_changed_publisher
from microdrop_application.views.microdrop_pane import MicrodropCentralCanvas

# Microdrop utils imports.
from microdrop_utils.dock_pane_toggle_groups import BlockedDockPaneToggleGroup
from microdrop_utils.dramatiq_controller_base import (
    basic_listener_actor_routine,
    generate_class_method_dramatiq_listener_actor,
)
from microdrop_utils.i_dramatiq_controller_base import IDramatiqControllerBase

# Local imports.
from .consts import (
    FILE_MENU_EXIT_GROUP_ID,
    FILE_MENU_SUBMENUS_GROUP_ID,
    PKG,
)
from .dialogs.pyface_wrapper import YES, confirm, information
from .menus import AdvancedModeAction, MinimizeWindowAction, ResetLayoutAction
from .preferences import MicrodropPreferences
from .touch_assist.actions import touch_assist_menu
from .touch_mode.help_controls import help_mode_action

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


@provides(IDramatiqControllerBase)
class MicrodropTask(Task):
    ##########################################################
    # 'IDramatiqControllerBase' interface.
    ##########################################################

    dramatiq_listener_actor = Instance(dramatiq.Actor)
    microdrop_preferences = Instance(MicrodropPreferences)

    listener_name = f"{PKG}_listener"

    #### 'MicrodropTask' interface #########################

    def _microdrop_preferences_default(self):
        return MicrodropPreferences(preferences=self.window.application.preferences)

    def listener_actor_routine(self, message, topic):
        return basic_listener_actor_routine(self, message, topic)

    def traits_init(self):
        """
        This function needs to be here to let the listener be initialized to
        the default value automatically.
        We just do it manually here to make the code clearer.
        We can also do other initialization routines here if needed.

        This is equivalent to doing:

        def __init__(self, **traits):
            super().__init__(**traits)

        """

        logger.info("Starting Microdrop listener")
        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=self.listener_name, class_method=self.listener_actor_routine
        )

    #### 'Task' interface #####################################################

    id = f"{PKG}.task"
    name = PKG.title().replace("_", " ")

    menu_bar = SMenuBar(
        # Envisage's TasksPlugin adds Exit to "MenuBar/File" with no position
        # hint, so it lands at the end of whichever group comes last: the Exit
        # group, after Minimize.
        SMenu(
            SGroup(id=FILE_MENU_SUBMENUS_GROUP_ID),
            SGroup(MinimizeWindowAction(), id=FILE_MENU_EXIT_GROUP_ID),
            id="File",
            name="&File",
        ),
        SMenu(AdvancedModeAction(), id="Edit", name="&Edit"),
        SMenu(touch_assist_menu(), id="Tools", name="&Tools"),
        SMenu(
            TaskToggleGroup(),
            SGroup(ResetLayoutAction(), id="LayoutGroup"),
            id="View",
            name="&View",
        ),
        SMenu(help_mode_action(), id="Help", name="&Help"),
    )

    @observe("extra_actions, extra_actions:items")
    def _swap_in_blocked_dock_pane_toggle_group(self, event):
        """Replace Envisage's flat dock pane toggle group with one that lists
        panes naming a View-menu block together, in the same menu position."""
        # Reassigning the whole list is observed too: a live menu-bar rebuild
        # (rebuild_menu_bar_live) rebuilds it from the stock extensions.
        additions = event.added if hasattr(event, "added") else event.new

        for addition in list(additions):
            if addition.factory is not DockPaneToggleGroup:
                continue

            self.extra_actions[self.extra_actions.index(addition)] = SchemaAddition(
                id=addition.id,
                factory=BlockedDockPaneToggleGroup,
                path=addition.path,
                # Plugin items sit before TaskToggleGroup and so below the
                # dock pane toggles, which lead the menu.
                absolute_position="first",
            )

    def create_central_pane(self):
        """Create the central pane with the device viewer widget with a default view."""

        return MicrodropCentralCanvas()

    def create_dock_panes(self):
        """Create any dock panes needed for the task."""
        return []

    def activated(self):
        """Called when the task is activated."""
        logger.info("Microdrop task activated")

    ###########################################################################
    # Protected interface.
    ###########################################################################

    # ------------------ Trait initializers ---------------------------------

    def _default_layout_default(self):

        right = VSplitter(
            PaneItem("dropbot_status_and_controls.dock_pane"),
            # PPT-9 (#371): the pluggable protocol tree replaces the deleted
            # legacy protocol_grid dock pane. We want this to take up as much
            # space as it can.
            PaneItem("pluggable_protocol_tree.dock_pane"),
        )

        return TaskLayout(
            right=right,
            left=PaneItem(
                "device_viewer.dock_pane", width=1000
            ),  # we want this to take up as much space as it can
        )

    ##########################################################
    # Public interface.
    ##########################################################
    def show_help(self):
        """Show the help dialog."""
        logger.info("Showing help dialog.")

    def _on_shorts_detected_triggered(self, message):
        """
        Handle shorts-detected messages. Parse the shorted channels and emit
        a Qt signal so the UI thread can show a confirmation dialog.
        """
        signal = ShortsDetectedSignal.model_validate_json(message)
        shorts = signal.shorted_channels
        if shorts:
            logger.info(f"Shorts detected on channels: {shorts}")
        else:
            logger.info("No Shorts detected")

        GUI.invoke_later(
            lambda: self._handle_shorts_detected_dialog_user_input(
                self._on_shorts_detected_dialog(shorts, signal.show_window), shorts
            )
        )

    def _on_shorts_detected_dialog(self, shorted_channels: list, show_window: bool):
        """Offer the user the option to disable shorted channels (runs in UI thread).

        A no-shorts result is always reported when the publisher forced
        `show_window` — the user asked for the check, so the suppress
        preference does not apply. Spontaneous signals honour it.
        """

        if shorted_channels:
            channels_str = ", ".join(str(ch) for ch in shorted_channels)
            return confirm(
                parent=None,
                title="Shorts Detected",
                message=(
                    f"Shorts detected on channels: [{channels_str}].<br><br>"
                    "<b>[RISKY]</b> Would you like keep these channels enabled?"
                ),
            )

        elif show_window:
            information(
                None, title="No Shorts Detected", message="No shorts were detected."
            )
            return None

        elif not self.microdrop_preferences.suppress_no_shorts_information:
            _, checked = information(
                None,
                title="No Shorts Detected",
                message="No shorts were detected.",
                checkbox_text="Do not show again (can be undone from preferences)",
            )

            self.microdrop_preferences.suppress_no_shorts_information = checked

            return None

    @staticmethod
    def _handle_shorts_detected_dialog_user_input(result, shorts):
        if result == YES:
            # do nothing, user wants to keep shorted channels enabled
            logger.info(f"User chose to enable shorted channels: {shorts}")
        else:
            logger.info("User declined to enable shorted channels")
            # frontend disable
            disabled_channels_changed_publisher.publish(disabled_channels=shorts)
