# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Run MicroDrop's plugin layers.

Only light modules are imported at module level: :func:`cli` runs the
source update step and opens the splash before any plugin module is
imported, so a moved checkout can never leave this process with mixed
versions.
"""

# Standard library imports.
import contextlib
import os
import signal
import sys
import time
from functools import partial

# Enthought library imports.
from envisage.ui.tasks.tasks_application import TasksApplication
from pyface.qt.QtWidgets import QApplication

# Microdrop package imports.
from remote_portal.consts import LAUNCH_JOIN, LAUNCH_QUIT, LAUNCH_REMOTE, MODE_JOIN

# Microdrop utils imports.
from microdrop_utils.app_setup_helpers import microdrop_runner_setup

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _configure_raspberry_pi():
    """Set the Raspberry Pi's Qt media backend and camera tuning."""
    from microdrop_utils.libcamera_tuning import disable_libcamera_autofocus
    from microdrop_utils.system_config import is_rpi

    if not is_rpi():
        return

    os.environ["QT_MEDIA_BACKEND"] = "gstreamer"
    print("Detected Raspberry Pi. Setting QT_MEDIA_BACKEND to gstreamer")

    # Before any camera opens: the camera panel drives the CSI camera's lens.
    disable_libcamera_autofocus()


def stop_app(app, signum, frame):
    print("Shutting down...")
    # A UI application exits, so that TasksApplication.exit() can save its
    # state; a backend application has no exit(), so it stops.
    if isinstance(app, TasksApplication):
        app.exit()
    else:
        app.stop()
    sys.exit(0)


def _split_deferred_plugins(plugins, application):
    """Separate the plugins to start after the main window has painted.

    ``plugins`` mixes plugin classes and ``DeferredPlugin`` declarations.
    A window-less application has no window to wait for, so it imports and
    starts its deferred plugins with the rest.

    Returns
    -------
    tuple of list
        The plugin classes to start now, and the deferred declarations.
    """
    from microdrop_utils.deferred_plugins import DeferredPlugin

    deferred_plugins = [p for p in plugins if isinstance(p, DeferredPlugin)]

    if issubclass(application, TasksApplication):
        return [p for p in plugins if p not in deferred_plugins], deferred_plugins

    return [
        p.import_class() if isinstance(p, DeferredPlugin) else p for p in plugins
    ], []


def main(plugins, contexts, application, persist, splash_screen=None):
    """
    Run the application.

    **Note**
    The order of plugins matters. This determines whose start routine will be
    run first, and whose contributions will be prioritized. For example: the
    microdrop plugin and the tasks contributes a preferences dialog service.
    The dialog contributed by the plugin listed first will be used. That is
    how the envisage application get_service method works.

    ``splash_screen`` is a splash the launcher already opened; the
    application takes it over instead of opening its own.
    """
    from examples.plugin_consts import with_notifications_demo, with_updates_panel

    from microdrop_style.helpers import style_app

    _configure_raspberry_pi()

    app_instance = QApplication.instance() or QApplication(sys.argv)

    style_app(app_instance)

    # Launchers pass saved plugin lists, which may predate the Updates panel.
    plugins = with_updates_panel(plugins)

    # Dev only: MICRODROP_NOTIFICATIONS_DEMO=1 adds the notifications Demo menu.
    plugins = with_notifications_demo(plugins)

    plugins, deferred_plugins = _split_deferred_plugins(plugins, application)

    print(f"Instantiating application {application} with plugins {plugins}")

    # Instantiate plugins
    plugin_instances = [plugin() for plugin in plugins]

    application_traits = {"plugins": plugin_instances}

    if splash_screen is not None:
        application_traits["splash_screen"] = splash_screen

    #### Startup application with context

    # contextlib.ExitStack is a context manager that allows you to stack
    # multiple context managers.
    with contextlib.ExitStack() as stack:
        for context, kwargs in contexts:
            stack.enter_context(context(**kwargs))

        # Instantiate application
        app = application(**application_traits)

        # Register signal handlers
        stop_app_func = partial(stop_app, app)
        signal.signal(signal.SIGINT, stop_app_func)
        signal.signal(signal.SIGTERM, stop_app_func)

        if deferred_plugins:
            app.deferred_plugins = deferred_plugins

        if not persist:
            app.run()

            return

        # A headless Application's run() stops it the moment it starts; keep
        # its plugins running until a signal reaches stop_app.
        if not app.start():
            logger.error("The backend application did not start.")

            sys.exit(1)

        while True:
            time.sleep(0.001)


def _find_remote_connection(id_or_name, parser):
    """Return the saved remote connection ``--remote`` names, or exit."""
    from remote_portal.store import ConnectionStore

    connection = ConnectionStore().find(id_or_name)

    if connection is None:
        parser.error(f"no saved remote connection {id_or_name!r}")

    return connection


def _exit_on_remote_session_error(exc, splash_screen):
    """Tell the user why the remote session could not start, then exit."""
    # Lazy: the styled dialogs pull in the notifications package.
    from microdrop_application.dialogs.pyface_wrapper import error

    logger.error(f"Remote session failed: {exc}")

    if splash_screen is not None:
        splash_screen.close()

    error(None, str(exc), title="Portable DropBot Unavailable")

    sys.exit(1)


def _remote_microdrop_running(connection, splash_screen):
    """Return whether the Pi already runs MicroDrop, probed as the portal's
    card does, or tell the user why the Pi cannot be reached and exit."""
    # Lazy: the SSH steps import paramiko.
    from remote_portal.ssh_setup import (
        check_connection,
        describe_ssh_error,
        is_expected_ssh_error,
    )
    from remote_portal.store import ConnectionStore

    try:
        pi_running = check_connection(connection, ConnectionStore())

    except Exception as exc:
        if not is_expected_ssh_error(exc):
            raise

        _exit_on_remote_session_error(describe_ssh_error(exc), splash_screen)

    if pi_running:
        logger.info(f"MicroDrop is already running on {connection.name}; joining it.")

    return bool(pi_running)


def _join_remote_microdrop(stack, connection, splash_screen):
    """Point this process at the Pi's running MicroDrop until ``stack``
    closes, or tell the user why it cannot and exit."""
    from remote_portal.join_session import joined_session_context
    from remote_portal.remote_session import RemoteSessionError

    try:
        stack.enter_context(joined_session_context(connection))

    except RemoteSessionError as exc:
        _exit_on_remote_session_error(exc, splash_screen)


def cli():
    """Parse the command line and run the selected plugin layers.

    Also the target of the ``microdrop`` console script, which is how a packed
    install (no source checkout to run this file from) launches the app.
    """

    # Required before anything spawns a process on Windows,
    # and a no-op elsewhere.
    import multiprocessing

    multiprocessing.freeze_support()

    import argparse

    parser = argparse.ArgumentParser(description="Run the device viewer plugins.")

    parser.add_argument(
        "--device",
        type=str,
        choices=["dropbot", "opendrop", "portable", "mock"],
        default="dropbot",  # Sets a default if the user doesn't provide the flag
        help="Specify the device to use: 'dropbot', 'opendrop' or 'portable'",
    )

    parser.add_argument(
        "--plugins",
        nargs="+",
        choices=["frontend", "backend", "services"],
        default=["frontend", "backend"],
        help="Which plugin layers to load (space-separated). 'frontend' also pulls in "
        "the colocated service plugins. Default: frontend backend.",
    )

    parser.add_argument(
        "--remote",
        metavar="CONNECTION",
        default=None,
        help="Drive a portable DropBot saved in the remote portal (its id or "
        "name) from this GUI, without showing the portal.",
    )

    args = parser.parse_args()
    selected = set(args.plugins)
    device = args.device
    remote_connection = None
    join_remote = False

    if args.remote is not None:
        remote_connection = _find_remote_connection(args.remote, parser)
        join_remote = remote_connection.mode == MODE_JOIN
        selected, device = {"frontend"}, "portable"

    # A GUI process when the frontend is loaded; otherwise a persistent
    # headless backend process.
    has_frontend = "frontend" in selected

    # The splash goes up right after the local source update step and before
    # the plugin imports, the slow part of startup; the plugin modules load
    # only once the update step has returned. The remote portal, when turned
    # on, comes between the two.
    splash_screen, launch_choice = microdrop_runner_setup(
        show_splash_screen=has_frontend,
        offer_remote_portal=has_frontend and remote_connection is None,
    )

    if launch_choice is not None and launch_choice.kind == LAUNCH_QUIT:
        sys.exit(0)

    if launch_choice is not None and launch_choice.kind in (LAUNCH_REMOTE, LAUNCH_JOIN):
        remote_connection = launch_choice.connection
        join_remote = launch_choice.kind == LAUNCH_JOIN
        selected, device = {"frontend"}, "portable"

    # As from the portal's card: the Pi's own running MicroDrop holds the
    # Redis port mirror and takeover tunnel to, so --remote joins it instead.
    if args.remote is not None and not join_remote:
        join_remote = _remote_microdrop_running(remote_connection, splash_screen)

    # Joining a Pi's running MicroDrop points every Redis client of this
    # process at its Redis, so it happens before any plugin module (and so
    # any actor) is imported, and lasts until the application has closed.
    with contextlib.ExitStack() as join_stack:
        if join_remote:
            _join_remote_microdrop(join_stack, remote_connection, splash_screen)

        _run_plugin_layers(
            selected, device, remote_connection, join_remote, splash_screen
        )


def _run_plugin_layers(selected, device, remote_connection, join_remote, splash_screen):
    """Import and run the selected plugin layers for ``device``.

    ``remote_connection`` is the portable DropBot this GUI drives, if any;
    ``join_remote`` says this process already joined its running MicroDrop.
    """
    has_frontend = "frontend" in selected

    from examples.plugin_consts import (
        BACKEND_APPLICATION,
        BACKEND_PLUGINS,
        DEFERRED_FRONTEND_PLUGINS,
        DROPBOT_BACKEND_PLUGINS,
        DROPBOT_FRONTEND_PLUGINS,
        FRONTEND_APPLICATION,
        FRONTEND_PLUGINS,
        MOCK_DROPBOT_BACKEND_PLUGINS,
        MOCK_DROPBOT_FRONTEND_PLUGINS,
        OPENDROP_BACKEND_PLUGINS,
        OPENDROP_FRONTEND_PLUGINS,
        PORTABLE_DROPBOT_FRONTEND_PLUGINS,
        REQUIRED_CONTEXT,
        REQUIRED_PLUGINS,
        SERVER_CONTEXT,
        SERVICE_PLUGINS,
        _lazy_load_portable_dropbot_plugins,
    )

    plugins = list(REQUIRED_PLUGINS)

    if "frontend" in selected:
        plugins += FRONTEND_PLUGINS
        if device == "dropbot":
            plugins += DROPBOT_FRONTEND_PLUGINS
        elif device == "opendrop":
            plugins += OPENDROP_FRONTEND_PLUGINS
        elif device == "portable":
            plugins += PORTABLE_DROPBOT_FRONTEND_PLUGINS
        elif device == "mock":
            plugins += MOCK_DROPBOT_FRONTEND_PLUGINS + DROPBOT_FRONTEND_PLUGINS

    # Service plugins are host-bound by trust and must colocate with the GUI,
    # so they load alongside the frontend as well as on explicit request.
    if "frontend" in selected or "services" in selected:
        plugins += SERVICE_PLUGINS

    # After the service plugins, which a GUI process defers too: deferred
    # plugins of equal priority load in list order, so a UI never runs
    # before its service.
    if "frontend" in selected:
        plugins += DEFERRED_FRONTEND_PLUGINS

    if "backend" in selected:
        plugins += BACKEND_PLUGINS
        if device == "dropbot":
            plugins += DROPBOT_BACKEND_PLUGINS
        elif device == "opendrop":
            plugins += OPENDROP_BACKEND_PLUGINS
        elif device == "portable":
            plugins += _lazy_load_portable_dropbot_plugins()
        elif device == "mock":
            plugins += MOCK_DROPBOT_BACKEND_PLUGINS

    # De-duplicate while preserving load order (matters for service priority).
    plugins = list(dict.fromkeys(plugins))

    # The frontend host owns the Redis server; a backend-only process is
    # assumed to be remote and connects to an already-running Redis.
    contexts = (SERVER_CONTEXT + REQUIRED_CONTEXT) if has_frontend else REQUIRED_CONTEXT

    # Joined, the Pi's own Redis and app carry on: this process brings only
    # its workers. Otherwise the portable DropBot's half joins this machine's
    # Redis through the session's reverse tunnel, so it starts once Redis is
    # up and stops before Redis does.
    if join_remote:
        contexts = REQUIRED_CONTEXT

    elif remote_connection is not None:
        from remote_portal.remote_session import remote_session_context

        remote_context = (remote_session_context, {"connection": remote_connection})
        contexts = SERVER_CONTEXT + [remote_context] + REQUIRED_CONTEXT

    if remote_connection is None:
        remote_errors = ()

    else:
        from remote_portal.remote_session import RemoteSessionError

        remote_errors = (RemoteSessionError,)

    try:
        main(
            plugins=plugins,
            contexts=contexts,
            application=FRONTEND_APPLICATION if has_frontend else BACKEND_APPLICATION,
            persist=not has_frontend,
            splash_screen=splash_screen,
        )

    except remote_errors as exc:
        _exit_on_remote_session_error(exc, splash_screen)


if __name__ == "__main__":
    cli()
