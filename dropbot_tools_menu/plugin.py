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
from envisage.api import TASK_EXTENSIONS, Plugin
from envisage.ui.tasks.api import TaskExtension
from pyface.action.schema.schema_addition import SchemaAddition
from pyface.api import GUI
from traits.api import Bool, Instance, List, Str, observe

# Microdrop package imports.
from dropbot_controller.consts import (
    CHIP_INSERTED,
    DROPBOT_CONNECTED,
    DROPBOT_DISCONNECTED,
)
from message_router.consts import ACTOR_TOPIC_ROUTES
from microdrop_application.consts import PKG as microdrop_application_PKG

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    generate_class_method_dramatiq_listener_actor,
)

# Local imports.
from .consts import (
    ACTOR_TOPIC_DICT,
    PKG,
    RUN_SELF_TESTS_REQUEST,
    PKG_name,
    RunSelfTestsRequest,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class DropbotToolsMenuPlugin(Plugin):
    """Contributes the Tools > Dropbot menu, and owns the self-test window's
    model and listener for the whole session: the window can be closed and
    reopened mid-run, or after a run, and still shows its state."""

    #### 'IPlugin' interface ##################################################

    #: The plugin unique identifier.
    id = PKG + ".plugin"

    #: The plugin name (suitable for displaying to the user).
    name = f"{PKG_name} Plugin"

    #### Contributions to extension points made by this plugin ################

    contributed_task_extensions = List(contributes_to=TASK_EXTENSIONS)

    # This plugin wants some actors to be called using certain routing keys.
    actor_topic_routing = List([ACTOR_TOPIC_DICT], contributes_to=ACTOR_TOPIC_ROUTES)

    #: The task id to contribute task extension view to
    task_id_to_contribute_view = Str(default_value=f"{microdrop_application_PKG}.task")

    dropbot_connected = Bool(False)

    #: The self-test window's state; made in start(), dropped in stop().
    self_tests_model = Instance(
        "dropbot_tools_menu.self_tests.models.self_tests_model.DropbotSelfTestHubModel"
    )

    #: The window's one controller, reused for every open so the model's
    #: buttons have a single set of observers; made in start().
    self_tests_controller = Instance(
        "dropbot_tools_menu.self_tests.controllers.self_tests_controller."
        "DropbotSelfTestHubController"
    )

    #: Feeds the self-test signals to the model; made in start().
    self_tests_message_handler = Instance(
        "dropbot_tools_menu.self_tests.message_handlers.self_tests_message_handler."
        "DropbotSelfTestsMessageHandler"
    )

    #: Posts the self-test reminder (Needs attention) and records each
    #: completed full run; built on first use, off the launch path.
    self_test_reminder = Instance(
        "dropbot_tools_menu.self_test_reminder_controller.SelfTestReminderController"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_listener_actor()

    #### Trait initializers ###################################################

    def _self_test_reminder_default(self):
        from .self_test_reminder_controller import SelfTestReminderController

        return SelfTestReminderController()

    @observe("application:extra_plugins_loaded")
    def _start_self_test_reminder(self, event):
        """Post the reminder once the launch is over: the window painted and
        the deferred plugins in."""
        self.self_test_reminder.start()

    def start(self):
        # The window's view, matplotlib and dropbot.self_test load later: with
        # the first opening and the first result.
        from .self_tests.controllers.self_tests_controller import (
            DropbotSelfTestHubController,
        )
        from .self_tests.message_handlers.self_tests_message_handler import (
            DropbotSelfTestsMessageHandler,
        )
        from .self_tests.models.self_tests_model import DropbotSelfTestHubModel

        self.self_tests_model = DropbotSelfTestHubModel()
        self.self_tests_controller = DropbotSelfTestHubController(
            model=self.self_tests_model, application=self.application
        )
        self.self_tests_message_handler = DropbotSelfTestsMessageHandler(
            model=self.self_tests_model
        )

    def stop(self):
        self.self_test_reminder.stop()

        if self.self_tests_controller is not None:
            self.self_tests_controller.close_panel()
            self.self_tests_controller = None

        if self.self_tests_message_handler is not None:
            self.self_tests_message_handler.teardown()
            self.self_tests_message_handler = None

        self.self_tests_model = None

    def _contributed_task_extensions_default(self):

        return [
            TaskExtension(
                task_id=self.task_id_to_contribute_view,
                actions=[
                    SchemaAddition(
                        factory=self.dropbot_tools_menu_factory,
                        path="MenuBar/Tools",
                    )
                ],
            )
        ]

    @observe("application:application_initialized")
    def on_application_initialized(self, event):
        # Wait for the window to be created
        if self.application.active_window is None:
            # If window is not created yet, observe the window creation
            self.application.on_trait_change(self._on_window_created, "active_window")
            return

    def _on_window_created(self, window):
        """Called when the application window is created."""
        if window is not None:
            # Remove the observer since we don't need it anymore
            self.application.on_trait_change(
                self._on_window_created, "active_window", remove=True
            )

    def open_self_tests(self, window=None):
        """Open the self-test window over the application ``window``, or
        bring the open one to the front."""

        # A request can still arrive once the plugin has stopped.
        if self.self_tests_controller is None:
            return

        parent = window.control if window is not None else None
        self.self_tests_controller.open_panel(parent)

    def _listener_actor_routine(self, message, topic):
        if topic == CHIP_INSERTED:
            logger.debug(f"Received {topic} signal")
            self.dropbot_connected = True
            logger.info("Chip inserted signal received; marking DropBot connected")
        elif topic == DROPBOT_DISCONNECTED:
            logger.debug(f"Received {topic} signal")
            self.dropbot_connected = False
            GUI.invoke_later(self._forget_shorts)
            logger.info(f"Dropbot connected: {self.dropbot_connected}")
        elif topic == DROPBOT_CONNECTED:
            logger.debug(f"Received {topic} signal")
            self.dropbot_connected = True
            logger.info(f"Dropbot connected: {self.dropbot_connected}")
        elif topic == RUN_SELF_TESTS_REQUEST:
            RunSelfTestsRequest.model_validate_json(message or "{}")
            GUI.invoke_later(self._open_requested_self_tests)

    def _forget_shorts(self):
        # The plugin may have stopped since the signal.
        if self.self_tests_model is not None:
            self.self_tests_model.forget_shorts()

    def _open_requested_self_tests(self):
        self.open_self_tests(self.application.active_window)

    @observe("dropbot_connected")
    def _tell_self_test_reminder(self, event):
        self.self_test_reminder.connected = event.new

    @observe("self_tests_message_handler:run_finished")
    def _tell_self_test_reminder_of_run(self, event):
        self.self_test_reminder.run_finished(event.new)

    def _setup_listener_actor(self):
        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=f"{PKG}_listener", class_method=self._listener_actor_routine
        )

    def dropbot_tools_menu_factory(self):
        from .menus import dropbot_tools_menu_factory

        return dropbot_tools_menu_factory(plugin=self)
