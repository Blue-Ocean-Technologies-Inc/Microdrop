# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# sys imports

# Standard library imports.
import os
import pickle
from pathlib import Path

# Enthought library imports.
from envisage.ui.tasks.api import TasksApplication, VetoableTaskWindowEvent
from envisage.ui.tasks.tasks_application import DEFAULT_STATE_FILENAME
from pyface.image_resource import ImageResource
from pyface.qt import QtWidgets
from pyface.splash_screen import SplashScreen
from pyface.tasks.api import TaskWindowLayout
from traits.api import (
    Bool,
    DelegatesTo,
    Directory,
    Event,
    Instance,
    List,
    Property,
    observe,
)
from traits.etsconfig.api import ETSConfig

# Microdrop package imports.
from dropbot_controller.consts import START_DEVICE_MONITORING
from news.consts import NEWS_PLUGIN_ID
from news.consts import PKG as NEWS_PKG

# Microdrop style imports.
from microdrop_style.helpers import (
    apply_color_scheme,
    apply_dock_separator_style,
    is_dark_mode,
)

# Microdrop utils imports.
from microdrop_utils.application_home import configure_application_home
from microdrop_utils.deferred_plugins import DeferredPlugin
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.file_drop_filter import install_text_input_file_drop_guard
from microdrop_utils.isolating_plugin_manager import IsolatingPluginManager
from microdrop_utils.splash_screen import MicrodropSplashScreen
from microdrop_utils.system_config import is_rpi
from microdrop_utils.tasks_runtime_helpers import describe_dock_widgets

# Local imports.
from .consts import (
    CHANGELOG_PATH,
    ESSENTIAL_PLUGIN_IDS,
    EXPERIMENT_DIR,
    PREVIOUS_CHANGELOG_FILENAME,
)
from .helpers import (
    get_microdrop_redis_globals_manager,
    resolve_dock_separator_style,
)
from .launch_garbage_collection import LaunchGarbageCollectionPause
from .preferences import MicrodropPreferences
from .touch_mode.controller import TouchModeController

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


configure_application_home()


def _show_beta_disclaimer():
    """Show beta disclaimer once. Stores a marker file after first display."""
    from microdrop_application.dialogs.pyface_wrapper import disclaimer

    marker = Path(ETSConfig.application_home) / ".beta_disclaimer_accepted"
    if marker.exists():
        return

    disclaimer_text = """
    <b>Microdrop</b> is an open-source <b>beta</b> provided for testing and
    evaluation.<br><br>
    It may contain bugs or unexpected behaviour.<br><br>
    Please validate results in your own workflows and ensure your data is
    properly backed up.<br><br>
    Provided under <b>AGPLv3</b> without warranty. Use at your own risk."""

    disclaimer(None, message=disclaimer_text)

    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("Beta disclaimer accepted.")


def _show_whats_new():
    """Show a What's New dialog with changelog sections added since the last run.

    Mirrors the beta-disclaimer marker pattern: the changelog text as of the
    previous run is cached in application_home/.previous_changelog, anything
    newly prepended to CHANGELOG.md since then (commitizen prepends a section
    per release) is rendered in an information dialog, and the cache is
    refreshed. The first ever run only seeds the cache so users aren't
    greeted with the entire history.
    """
    from microdrop_application.dialogs.pyface_wrapper import information

    from microdrop_utils.markdown_helpers import changelog_sections_added_since
    from microdrop_utils.pyside_helpers import markdown_text_to_html

    if not CHANGELOG_PATH.exists():
        return
    current_changelog = CHANGELOG_PATH.read_text(encoding="utf-8")

    cache = Path(ETSConfig.application_home) / PREVIOUS_CHANGELOG_FILENAME
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(current_changelog, encoding="utf-8")
        return

    new_sections = changelog_sections_added_since(
        cache.read_text(encoding="utf-8"), current_changelog
    )
    if not new_sections.strip():
        return

    information(
        None, markdown_text_to_html(new_sections), title="What's New?", cancel=False
    )

    cache.write_text(current_changelog, encoding="utf-8")


class MicrodropApplication(TasksApplication):
    """Device Viewer application based on enthought envisage's tasks application."""

    #### 'IApplication' interface #############################################

    # The application's globally unique identifier.
    id = "microdrop.frontend.app"

    # The application's user-visible name.
    name = "Microdrop Next Gen"

    #### 'TasksApplication' interface #########################################

    #: The filename that the application uses to persist window layout
    #: information.
    state_filename = DEFAULT_STATE_FILENAME

    # The default window-level layout for the application.
    default_layout = List(TaskWindowLayout)

    # Whether to restore the previous application-level layout on startup.
    always_use_default_layout = Property(Bool)

    # experiments directory
    experiments_directory = Property(Directory)
    current_experiment_directory = Property(Directory)
    experiment_changed = Event()

    # branding
    icon = Instance(ImageResource)
    splash_screen = Instance(SplashScreen)

    #### 'Application' interface ##############################################

    preferences_helper = Instance(MicrodropPreferences)

    #: Per-plugin load records (a ``PluginLoadStatus``). The launch-time
    #: plugin start and runtime plugin-group enables write here;
    #: plugin_management shows them in the status bar.
    plugin_load_status = DelegatesTo("plugin_manager", prefix="load_status")

    #: Ids of the plugins MicroDrop cannot run without (default:
    #: ``consts.ESSENTIAL_PLUGIN_IDS``). A failure to start one of these fails
    #: the launch; any other failing plugin is skipped and rolled back. A run
    #: script may pass its own list to the constructor.
    essential_plugin_ids = DelegatesTo("plugin_manager")

    #: Plugins the run script defers until the main window has painted, with
    #: the dock panes each declares. plugin_management shows placeholders for
    #: those panes and starts the plugins one at a time after launch.
    deferred_plugins = List(Instance(DeferredPlugin))

    ######### Extra 'Application' Events #############################################

    extra_plugins_loaded = Event(
        desc="Fired once the plugin groups and deferred plugins loaded after "
        "app initialization have all been started"
    )

    #: Whether the dock separators already re-style on colour-scheme changes.
    _dock_separator_follows_color_scheme = Bool(False)

    #: Applies the touch_mode preference to the running app; MicrodropPlugin
    #: follows it to show the Help-mode toggle in the status bar.
    touch_mode_controller = Instance(TouchModeController, ())

    #: Keeps full garbage-collector passes out of the launch, from here
    #: until the deferred plugins have loaded.
    launch_gc_pause = Instance(LaunchGarbageCollectionPause)

    ###########################################################################
    # Private interface.
    ###########################################################################

    #### Trait initializers ###################################################

    # note: The _default after a trait name to define a method is a
    # convention to indicate that the trait is a default value for another
    # trait.

    def _default_layout_default(self):
        """
        Trait initializer for the default_layout task, which is the active
        task to be displayed. It is gotten from the preferences.
        """
        active_task = self.preferences_helper.default_task
        tasks = [factory.id for factory in self.task_factories]
        return [TaskWindowLayout(*tasks, active_task=active_task, size=(800, 600))]

    def _plugin_manager_default(self):
        """Start plugins one at a time, skipping non-essential failures."""
        return IsolatingPluginManager(
            application=self, essential_plugin_ids=ESSENTIAL_PLUGIN_IDS
        )

    def _preferences_helper_default(self):
        """
        Retrieve the preferences from the preferences file using the
        DeviceViewerPreferences class.
        """
        return MicrodropPreferences(preferences=self.preferences)

    def _icon_default(self):
        icon_path = (
            Path(__file__).parent.parent
            / "microdrop_style"
            / "icons"
            / "Microdrop_Icon.png"
        )
        return ImageResource(str(icon_path))

    def _splash_screen_default(self):
        """Fallback for launchers that did not open the splash themselves."""
        return MicrodropSplashScreen()

    #### Trait property getter/setters ########################################

    # the _get and _set tags in the methods are used to define a getter and
    # setter for a trait property.

    def _get_always_use_default_layout(self):
        return self.preferences_helper.always_use_default_layout

    def _get_experiments_directory(self) -> Path:
        return Path(self.preferences_helper.EXPERIMENTS_DIR)

    def _get_current_experiment_directory(self) -> Path:
        # try to get experiment directory from app globals
        globals = get_microdrop_redis_globals_manager()

        current_exp_dir = globals.get("experiment_directory", None)

        if current_exp_dir is None:
            current_exp_dir = EXPERIMENT_DIR
            globals["experiment_directory"] = EXPERIMENT_DIR

        return self.experiments_directory / current_exp_dir

    def _set_current_experiment_directory(self, directory: Path):
        if not isinstance(directory, Path):
            directory = Path(directory)

        globals = get_microdrop_redis_globals_manager()
        globals["experiment_directory"] = directory.stem

        self._get_current_experiment_directory().mkdir(parents=True, exist_ok=True)

        self.experiment_changed = True

    @observe("started, preferences_helper:color_scheme")
    def _apply_color_scheme_preference(self, event):
        """Apply the colour-scheme preference once plugins have started (before
        the first window is created) and again whenever it changes.
        """
        apply_color_scheme(self.preferences_helper.color_scheme)

    @observe(
        "started, preferences_helper:dock_separator_color_mode, "
        "preferences_helper:dock_separator_color"
    )
    def _apply_dock_separator_preference(self, event):
        """Style the dock separators from the preference, and again whenever it
        or the colour scheme changes (Qt passes the scheme as ``event``).
        """
        if not self._dock_separator_follows_color_scheme:
            style_hints = QtWidgets.QApplication.styleHints()
            style_hints.colorSchemeChanged.connect(
                self._apply_dock_separator_preference
            )
            self._dock_separator_follows_color_scheme = True

        preferences = self.preferences_helper

        apply_dock_separator_style(
            *resolve_dock_separator_style(
                preferences.dock_separator_color_mode,
                preferences.dock_separator_color.name(),
                is_dark_mode(),
                is_rpi(),
            )
        )

    @observe("started")
    def _install_text_input_file_drop_guard(self, event):
        """Keep file drags from typing their path into any text input."""
        install_text_input_file_drop_guard(QtWidgets.QApplication.instance())

    @observe("started, preferences_helper:touch_mode")
    def _apply_touch_mode_preference(self, event):
        """Turn Touch mode on or off from the preference, at start and live."""
        self.touch_mode_controller.enabled = self.preferences_helper.touch_mode

    @observe("application_initialized")
    def _on_application_initialized(self, event):
        logger.info("Application Initialized")
        _show_beta_disclaimer()

        # The news plugin shows the release notes in the notifications
        # drawer instead; without it, the dialog does.
        if not self._news_shows_release_notes():
            _show_whats_new()

        logger.info("Requesting Dropbot Search")
        publish_message(message="", topic=START_DEVICE_MONITORING)

    def _news_shows_release_notes(self):
        """Whether the news plugin is loaded, or will be once the window has
        painted (a deferred plugin)."""
        if self.get_plugin(NEWS_PLUGIN_ID) is not None:
            return True

        return any(
            deferred.spec.startswith(f"{NEWS_PKG}.")
            for deferred in self.deferred_plugins
        )

    ############################# Initialization #############################
    def traits_init(self):
        self.launch_gc_pause = LaunchGarbageCollectionPause(application=self)
        self.launch_gc_pause.pause()

        self.current_experiment_directory.mkdir(parents=True, exist_ok=True)
        logger.info(
            "Initialized microdrop application. Current experiment "
            f"directory: {self.current_experiment_directory}"
        )

    #### State persistence: survive layout-extraction failures ##############
    def _save_state(self):
        """Override so a layout pyface cannot serialise never blocks exit.

        ``TasksApplication.exit()`` calls this unguarded via
        ``_prepare_exit()``. Pyface's ``MainWindowLayout.get_layout_for_area``
        (pyface/ui/qt/tasks/main_window_layout.py) raises ``RuntimeError``
        when a dock-widget arrangement can't be expressed as nested
        splitters; left unguarded, that escapes ``exit()`` before any window
        is destroyed, so the window and app never close. Here it degrades to
        "layout not saved" for that window instead.
        """
        window_layouts = [
            layout
            for layout in map(self._window_layout_or_none, self.windows)
            if layout is not None
        ]

        if window_layouts:
            self._state.previous_window_layouts = window_layouts

        filename = os.path.join(self.state_location, self.state_filename)
        logger.debug(f"Saving application state to {filename}")

        try:
            with open(filename, "wb") as f:
                pickle.dump(self._state, f, protocol=self.layout_save_protocol)
        except Exception:
            logger.exception("Error while saving application state")
        else:
            logger.debug("Application state successfully saved")

    def _on_window_closing(self, window, trait_name, event):
        """Override so a window whose layout cannot be read still closes.

        The base handler stores the closing window's layout unguarded, and
        pyface reads it from a Qt control that may already be gone; that
        window's layout is then just not saved.
        """
        self.window_closing = window_event = VetoableTaskWindowEvent(window=window)

        if window_event.veto:
            event.veto = True

            return

        window_layout = self._window_layout_or_none(window)

        if window_layout is not None:
            self._state.push_window_layout(window_layout)

        # Exiting implicitly with the last window: no other chance to save.
        if len(self.windows) == 1 and not self._explicit_exit:
            self._prepare_exit()

    def _window_layout_or_none(self, window):
        """Return ``window``'s layout, or None, with one warning, when pyface
        cannot read it.

        Pyface's ``MainWindowLayout`` reads the window's Qt control
        unguarded (an ``AttributeError`` once it is destroyed) and raises
        ``RuntimeError`` for a dock arrangement it cannot express as nested
        splitters.
        """

        if window.control is None:
            logger.warning(f"Window layout not saved for {window!r}: no window")

            return None

        try:
            return window.get_window_layout()

        except AttributeError as error:
            logger.warning(f"Window layout not saved for {window!r}: {error}")

        except RuntimeError as error:
            logger.warning(
                f"Could not save window layout for {window!r}: {error}\n"
                f"{describe_dock_widgets(window.control)}"
            )

        return None
