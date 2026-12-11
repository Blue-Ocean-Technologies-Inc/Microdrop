# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Sign in to and out of a private channel's host with ``pixi auth``.

pixi keeps one credential per host in the OS keychain. The token goes to
pixi only as one argv item of ``pixi auth login <host> --token <token>`` —
never through a shell, ``package_installer._run`` (whose errors echo the
command line), a log record or an exception message.
"""

# Standard library imports.
import subprocess

# Local imports.
from . import package_installer
from .channels import channel_host

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Stands in for the token wherever pixi's output repeats it.
REDACTED = "***"


def _run_auth(arguments):
    """Run ``pixi auth <arguments>``; return (succeeded, combined output).
    Raises InstallError when pixi cannot be found."""
    try:
        proc = subprocess.run(
            [package_installer._pixi_executable(), "auth", *arguments],
            cwd=str(package_installer.WORKSPACE_DIR),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )

    except OSError as e:
        return False, str(e)

    return proc.returncode == 0, (proc.stderr.strip() or proc.stdout.strip())


def sign_in_to_channel(channel_url, token):
    """Store ``token`` as the credential of ``channel_url``'s host. Raises
    InstallError, without the token in its message, when pixi refuses."""
    host = channel_host(channel_url)
    succeeded, output = _run_auth(["login", host, "--token", token])

    if not succeeded:
        output = output.replace(token, REDACTED)
        logger.error(f"pixi auth login {host} failed")

        raise package_installer.InstallError(f"Signing in to {host} failed: {output}")

    logger.info(f"signed in to {host}")


def sign_out_of_channel(channel_url):
    """Remove the credential of ``channel_url``'s host. A failure is only
    logged: there may have been nothing to remove."""
    host = channel_host(channel_url)
    succeeded, output = _run_auth(["logout", host])

    if not succeeded:
        logger.warning(f"pixi auth logout {host} failed: {output}")

        return

    logger.info(f"signed out of {host}")
