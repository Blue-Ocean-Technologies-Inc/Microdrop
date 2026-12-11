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

On prefix.dev the browser sign-in needs no token from the user at all:
``pixi auth login prefix.dev --oauth --oauth-flow auth-code`` opens the
default browser, waits on a localhost redirect for the sign-in to finish and
stores a token pixi refreshes by itself. The flow is named explicitly because
pixi's own default is the device-code flow, which expects the user to read a
code off a terminal the GUI does not have.
"""

# Standard library imports.
import subprocess

# Local imports.
from . import package_installer
from .channels import channel_host
from .consts import BROWSER_SIGN_IN_TIMEOUT_S

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Stands in for the token wherever pixi's output repeats it.
REDACTED = "***"


def _run_auth(arguments, timeout=None):
    """Run ``pixi auth <arguments>``; return (succeeded, combined output).
    pixi is stopped after ``timeout`` seconds. Raises InstallError when pixi
    cannot be found."""
    try:
        proc = subprocess.run(
            [package_installer._pixi_executable(), "auth", *arguments],
            cwd=str(package_installer.WORKSPACE_DIR),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    except subprocess.TimeoutExpired:
        return False, f"no answer within {timeout} seconds"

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


def _terminate_process(proc):
    """Best-effort termination of a running auth subprocess."""
    if proc.poll() is not None:
        return

    try:
        proc.terminate()
    except OSError:
        # Process already exited between poll() and terminate().
        pass


def _run_auth_popen(arguments, *, timeout=None, cancel=None):
    """Run ``pixi auth <arguments>`` via Popen so ``cancel`` can terminate it.

    Return (succeeded, combined output). Raises InstallError when pixi cannot
    be found.
    """
    if cancel is not None and cancel.cancelled:
        return False, ""

    try:
        proc = subprocess.Popen(
            [package_installer._pixi_executable(), "auth", *arguments],
            cwd=str(package_installer.WORKSPACE_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as e:
        return False, str(e)

    if cancel is not None:
        cancel.add_callback(lambda: _terminate_process(proc))

    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass

        proc.communicate()

        return False, f"no answer within {timeout} seconds"

    return proc.returncode == 0, ((stderr or "").strip() or (stdout or "").strip())


def sign_in_to_channel_with_browser(channel_url, *, cancel=None):
    """Sign in to ``channel_url``'s host in the user's browser and store the
    resulting credential. Blocks until the browser sign-in finishes,
    ``cancel`` terminates the process, or BROWSER_SIGN_IN_TIMEOUT_S passes.
    Raises InstallError when it fails."""
    host = channel_host(channel_url)
    arguments = ["login", host, "--oauth", "--oauth-flow", "auth-code"]
    succeeded, output = _run_auth_popen(
        arguments, timeout=BROWSER_SIGN_IN_TIMEOUT_S, cancel=cancel
    )

    if cancel is not None and cancel.cancelled:
        logger.info(f"cancelled browser sign-in to {host}")

        return

    if not succeeded:
        logger.error(f"pixi auth login {host} in the browser failed")

        raise package_installer.InstallError(f"Signing in to {host} failed: {output}")

    logger.info(f"signed in to {host} in the browser")


def sign_out_of_channel(channel_url):
    """Remove the credential of ``channel_url``'s host. A failure is only
    logged: there may have been nothing to remove."""
    host = channel_host(channel_url)
    succeeded, output = _run_auth(["logout", host])

    if not succeeded:
        logger.warning(f"pixi auth logout {host} failed: {output}")

        return

    logger.info(f"signed out of {host}")
