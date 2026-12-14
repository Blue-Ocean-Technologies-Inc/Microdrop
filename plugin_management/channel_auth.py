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
import os
import subprocess
import tempfile
from pathlib import Path

# Local imports.
from . import package_installer
from .channels import channel_host
from .consts import BROWSER_SIGN_IN_TIMEOUT_S

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Stands in for the token wherever pixi's output repeats it.
REDACTED = "***"

#: Environment variable telling pixi/rattler to use an override credentials file.
RATTLER_AUTH_FILE_ENV = "RATTLER_AUTH_FILE"


def _auth_env(auth_file):
    """Subprocess environment pointing pixi at ``auth_file``."""
    env = os.environ.copy()
    env[RATTLER_AUTH_FILE_ENV] = str(auth_file)

    return env


def _redact(text, *secrets):
    """Replace every non-empty secret in ``text`` with REDACTED."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)

    return text


def _run_auth(arguments, timeout=None, *, env=None):
    """Run ``pixi auth <arguments>``; return (succeeded, combined output).
    pixi is stopped after ``timeout`` seconds. Raises InstallError when pixi
    cannot be found."""
    try:
        proc = subprocess.run(
            [package_installer.pixi_executable(), "auth", *arguments],
            cwd=str(package_installer.WORKSPACE_DIR),
            env=env,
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


def sign_in_to_channel(channel_url, token, *, auth_file=None):
    """Store ``token`` as the credential of ``channel_url``'s host. When
    ``auth_file`` is given, store it in that temporary file instead of pixi's
    real credential store. Raises InstallError, without the token or temp path
    in its message, when pixi refuses."""
    host = channel_host(channel_url)
    env = _auth_env(auth_file) if auth_file is not None else None
    succeeded, output = _run_auth(["login", host, "--token", token], env=env)

    if not succeeded:
        secrets = [token]

        if auth_file is not None:
            secrets.extend([str(auth_file), str(Path(auth_file).parent)])

        output = _redact(output, *secrets)
        logger.error(f"pixi auth login {host} failed")

        raise package_installer.InstallError(f"Signing in to {host} failed: {output}")

    if auth_file is None:
        logger.info(f"signed in to {host}")


def verify_and_sign_in(channel_url, token, search_channel):
    """Check ``token`` against ``channel_url`` in a temporary credentials file
    before saving it to pixi's real credential store.

    1. ``pixi auth login`` with ``token`` into a temporary ``RATTLER_AUTH_FILE``.
    2. List the channel with ``search_channel(channel_url, env=...)`` using
       that temporary file.
    3. Only if step 2 succeeds, run the real ``pixi auth login`` so the saved
       credential is replaced.

    Returns the package list from ``search_channel``. The temporary directory
    is always removed, and neither its path nor ``token`` reaches a log line
    or exception message."""
    temp_dir = tempfile.TemporaryDirectory()

    try:
        auth_file = Path(temp_dir.name) / "auth.json"
        sign_in_to_channel(channel_url, token, auth_file=auth_file)
        env = _auth_env(auth_file)

        try:
            packages = search_channel(channel_url, env=env)
        except (
            package_installer.ChannelAccessError,
            package_installer.ChannelNotFoundError,
        ):
            raise
        except package_installer.InstallError as e:
            sanitized = _redact(str(e), token, str(auth_file), temp_dir.name)

            if sanitized != str(e):
                raise package_installer.InstallError(sanitized) from None

            raise

        sign_in_to_channel(channel_url, token)

        return packages
    finally:
        temp_dir.cleanup()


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
            [package_installer.pixi_executable(), "auth", *arguments],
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
            # Process already exited between timeout and kill().
            pass

        proc.communicate()

        return False, f"no answer within {timeout} seconds"

    return proc.returncode == 0, ((stderr or "").strip() or (stdout or "").strip())


def sign_in_to_channel_with_browser(channel_url, *, cancel=None):
    """Sign in to ``channel_url``'s host in the user's browser and store the
    resulting credential. Blocks until the browser sign-in finishes,
    ``cancel`` terminates the process, or BROWSER_SIGN_IN_TIMEOUT_S passes.
    Return True when sign-in succeeded, False when cancelled before it did,
    and raise InstallError on failure."""
    host = channel_host(channel_url)
    arguments = ["login", host, "--oauth", "--oauth-flow", "auth-code"]
    succeeded, output = _run_auth_popen(
        arguments, timeout=BROWSER_SIGN_IN_TIMEOUT_S, cancel=cancel
    )

    if succeeded:
        logger.info(f"signed in to {host} in the browser")

        return True

    if cancel is not None and cancel.cancelled:
        logger.info(f"cancelled browser sign-in to {host}")

        return False

    logger.error(f"pixi auth login {host} in the browser failed")

    raise package_installer.InstallError(f"Signing in to {host} failed: {output}")


def sign_out_of_channel(channel_url):
    """Remove the credential of ``channel_url``'s host. A failure is only
    logged: there may have been nothing to remove."""
    host = channel_host(channel_url)
    succeeded, output = _run_auth(["logout", host])

    if not succeeded:
        logger.warning(f"pixi auth logout {host} failed: {output}")

        return

    logger.info(f"signed out of {host}")
