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
import sys

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import configure_dramatiq_broker
from microdrop_utils.source_update_startup import (
    PROJECT_ROOT,
    apply_source_update_policy,
)
from microdrop_utils.web_engine_guard import block_web_engine_views_on_linux

# Logger import.
from logger.logger_service import get_logger, init_logger

logger = get_logger(__name__)


def _open_startup_splash_screen():
    """Open the MicroDrop splash and paint it."""
    # Imported here: it creates the QApplication, which must come after the
    # QtWebEngine block.
    from microdrop_utils.splash_screen import MicrodropSplashScreen

    splash_screen = MicrodropSplashScreen()
    splash_screen.open()

    return splash_screen


def _run_remote_portal_if_enabled():
    """Show the remote portal when it is turned on, and return its choice.

    Returns
    -------
    LaunchChoice or None
        None when the portal is off, so startup goes on unchanged.
    """
    # Imported here: the portal is opt-in, and a process without it should
    # not pay for its modules.
    from remote_portal.preferences import portal_enabled_at_startup

    if not portal_enabled_at_startup():
        return None

    from remote_portal.startup import run_portal

    return run_portal()


def microdrop_runner_setup(show_splash_screen=False, offer_remote_portal=False):
    """
    Common setup for all MicroDrop runner scripts.

    Configures the Dramatiq broker from redis_settings.json, adds the project
    root to sys.path so submodules are importable, keeps QtWebEngine views
    out of the process on Linux (see :mod:`microdrop_utils.web_engine_guard`),
    then logs the source version and applies the auto-update preference (see
    :func:`~microdrop_utils.source_update_startup.apply_source_update_policy`).
    When that moves the checkout to a newer release, it re-runs this command
    on the new version and exits with its exit code, so this call does not
    return. A development checkout is never moved. Optionally it then shows
    the remote portal (when its preference is on) and opens the splash
    screen, before the caller imports any plugin module.

    Must be called before importing any modules that use dramatiq.get_broker().

    Parameters
    ----------
    show_splash_screen : bool
        Open the splash after the update step, for a process that goes on to
        run the GUI application.
    offer_remote_portal : bool
        Show the remote portal before the splash, if the user turned it on.

    Returns
    -------
    tuple
        The open splash (``MicrodropSplashScreen``, for the GUI application to
        take over as its ``splash_screen``; None unless ``show_splash_screen``
        is set) and the portal's ``LaunchChoice`` (None when the portal was
        not shown).
    """
    configure_dramatiq_broker()

    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    # Handlers only attach when the LoggerPlugin starts, and a handler-less
    # root logger silently drops INFO records — without this, the version
    # line below never reaches the console. The plugin's later init_logger()
    # clears these handlers first, so nothing is duplicated.
    init_logger()

    # Before any plugin or TraitsUI editor can import QtWebEngine.
    block_web_engine_views_on_linux()

    apply_source_update_policy()

    # After the update step, for the same reason as the splash below; before
    # the splash, which would otherwise sit on top of it.
    launch_choice = _run_remote_portal_if_enabled() if offer_remote_portal else None

    # Only after the update step: on Windows a moved checkout re-runs the app
    # in a child while this process waits, and a splash opened earlier would
    # stay on top of the relaunched app. Also after init_logger(), which
    # would drop the splash's log handler.
    splash_screen = _open_startup_splash_screen() if show_splash_screen else None

    return splash_screen, launch_choice
