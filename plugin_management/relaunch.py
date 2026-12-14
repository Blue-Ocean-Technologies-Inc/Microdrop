# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Relaunch the running app into the default pixi environment so a
just-installed plugin's freshly-added dependencies become importable.

A live interpreter can't safely import packages added mid-run, so we re-exec
the same entry point under ``pixi run`` (the default environment).
"""

# Standard library imports.
import os
from pathlib import Path

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import (
    YES,
    confirm,
    escape_html_multiline,
    information,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The pixi workspace root (microdrop-py/, parent of src/) — has pyproject.toml.
WORKSPACE_DIR = Path(__file__).resolve().parents[2]


def confirm_and_relaunch(task, msg_html):
    """Offer to relaunch now (applies the change) or later. Shared by the
    Manage-Plugins and Browse-Plugins controllers. Degrades gracefully when
    there is no running application (e.g. the standalone installer demo, where
    ``task`` is None): it just reports that the change applies next launch."""
    application = getattr(getattr(task, "window", None), "application", None)

    if (
        application is not None
        and confirm(
            parent=None,
            title="Relaunch required",
            message=f"{msg_html}<br><br>Relaunch MicroDrop now to apply?",
            cancel=False,
        )
        == YES
    ):
        relaunch_app(application)

        return

    information(
        parent=None,
        title="Relaunch later",
        message="The change takes effect the next time you launch MicroDrop.",
    )


def relaunch_app(application=None):
    """Quit the app (if given) and re-exec into the default pixi environment by
    running the ``microdrop`` task. Best-effort: on failure, logs and returns so
    the caller can fall back to a message.

    ``--manifest-path`` points pixi at the workspace ``pyproject.toml`` so the
    task resolves regardless of the current working directory.
    """
    try:
        argv = [
            "pixi",
            "run",
            "--manifest-path",
            str(WORKSPACE_DIR / "pyproject.toml"),
            "microdrop",
        ]
        logger.info(f"relaunching into default env: {' '.join(argv)}")

        # Ask the envisage app to exit cleanly first (saves window state).
        if application is not None:
            try:
                exited = application.exit()
            except Exception:
                logger.exception("relaunch: application.exit() failed; continuing")
            else:
                if exited is False:
                    logger.info("relaunch cancelled: application exit was vetoed")

                    return

        # Replace this process with the pixi task.
        os.execvp(argv[0], argv)
    except Exception:
        logger.exception("relaunch into default env failed")


def finish_change(task, msg_html, ok, reason=""):
    """Report the outcome of an env change. ``ok`` means it is already live —
    say so and stop. Otherwise fall back to the standard relaunch offer,
    naming the ``reason`` the change could not be applied live so the prompt
    explains itself instead of reading as arbitrary nagging."""
    if ok:
        information(parent=None, title="Plugin ready", message=msg_html)

        return

    if reason:
        msg_html += (
            f"<br><br>Could not apply without a relaunch: "
            f"{escape_html_multiline(reason)}."
        )

    confirm_and_relaunch(task, msg_html)
