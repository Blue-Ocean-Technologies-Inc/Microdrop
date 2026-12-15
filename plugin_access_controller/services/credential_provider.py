# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Secure local pixi credential inspection and authenticated channel checks.

Reads stored credentials only through the ``pixi`` CLI, capturing stdout in
memory and never reading or parsing pixi's credential store file. Because
``pixi auth token <host>`` prints only the stored token without guaranteeing
OAuth refresh after browser sign-in, authenticated channel checks run
``pixi search * -c <channel_url> --json`` with an isolated fresh
``PIXI_CACHE_DIR`` so pixi's own OAuth-refreshing client validates access.

Tokens, fingerprints, authenticated URLs, and raw subprocess output never
leave this module and are never logged.
"""

# Standard library imports.
import os
import shutil
import subprocess
import tempfile
from enum import Enum
from pathlib import Path

# Enthought library imports.
from traits.api import Callable, Float, HasTraits

# Microdrop utils imports.
from microdrop_utils.environment_update import HTTP_ACCESS_STATUS_RE
from microdrop_utils.plugin_sources import channel_host, normalize_channel_url

# Local imports.
from ..consts import CREDENTIAL_SUBPROCESS_TIMEOUT_S

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class AuthCheckOutcome(str, Enum):
    """Sanitized result of an authenticated private-channel check."""

    AUTHORIZED = "authorized"
    DENIED = "denied"
    MISSING_CREDENTIAL = "missing_credential"
    NOT_FOUND = "not_found"
    TRANSIENT_ERROR = "transient_error"


def find_pixi_executable():
    """Return the path to ``pixi`` on PATH or ``~/.pixi/bin``, or None."""
    on_path = shutil.which("pixi")

    if on_path:
        return on_path

    default = (
        Path.home() / ".pixi" / "bin" / ("pixi.exe" if os.name == "nt" else "pixi")
    )

    if default.is_file():
        return str(default)

    return None


def _default_run_subprocess(args, *, timeout, env=None):
    """Run ``args`` with stdin closed and stdout/stderr captured in memory."""
    return subprocess.run(
        args,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _extract_http_status(text):
    """Extract an HTTP status code (401, 403, 404) from pixi error output."""
    if not text:
        return None

    match = HTTP_ACCESS_STATUS_RE.search(text)

    if not match:
        return None

    return int(match.group(1))


class PixiCredentialProvider(HasTraits):
    """Injectable seam for checking local pixi credentials and private access."""

    #: Subprocess timeout in seconds for each pixi invocation.
    timeout_s = Float(CREDENTIAL_SUBPROCESS_TIMEOUT_S)

    #: Injectable subprocess runner for pure unit tests.
    run_subprocess = Callable(_default_run_subprocess)

    #: Injectable pixi executable finder for pure unit tests.
    pixi_finder = Callable(find_pixi_executable)

    def has_credential(self, host):
        """Return True when pixi holds a stored credential for ``host``.

        Captures ``pixi auth token <host>`` stdout in memory only; the token
        is never returned or logged.
        """
        clean_host = (host or "").strip().lower()

        if not clean_host:
            return False

        pixi = self.pixi_finder()

        if not pixi:
            logger.warning("pixi executable not found during credential check")

            return False

        try:
            proc = self.run_subprocess(
                [pixi, "auth", "token", clean_host],
                timeout=self.timeout_s,
                env=None,
            )

        except subprocess.TimeoutExpired:
            logger.warning(f"pixi auth token timed out for {clean_host}")

            return False

        except OSError:
            logger.warning(f"pixi auth token could not run for {clean_host}")

            return False

        # Never log or expose proc.stdout / proc.stderr.
        return proc.returncode == 0 and bool((proc.stdout or "").strip())

    def check_channel_access(self, channel_url):
        """Verify access to ``channel_url`` through pixi with an isolated fresh
        ``PIXI_CACHE_DIR``. Returns an ``AuthCheckOutcome`` only."""
        normalized = normalize_channel_url(channel_url)
        host = channel_host(normalized)

        if not host:
            return AuthCheckOutcome.DENIED

        if not self.has_credential(host):
            return AuthCheckOutcome.MISSING_CREDENTIAL

        pixi = self.pixi_finder()

        if not pixi:
            return AuthCheckOutcome.TRANSIENT_ERROR

        temp_dir = tempfile.TemporaryDirectory(prefix="microdrop-pixi-probe-")

        try:
            env = os.environ.copy()
            env["PIXI_CACHE_DIR"] = temp_dir.name

            try:
                proc = self.run_subprocess(
                    [pixi, "search", "*", "-c", normalized, "--json"],
                    timeout=self.timeout_s,
                    env=env,
                )

            except subprocess.TimeoutExpired:
                logger.warning(f"authenticated pixi probe timed out for {normalized}")

                return AuthCheckOutcome.TRANSIENT_ERROR

            except OSError:
                logger.warning(
                    f"authenticated pixi probe failed to run for {normalized}"
                )

                return AuthCheckOutcome.TRANSIENT_ERROR

        finally:
            temp_dir.cleanup()

        if proc.returncode == 0:
            return AuthCheckOutcome.AUTHORIZED

        # Classify from status code in memory; never log subprocess output.
        combined = f"{proc.stderr or ''}\n{proc.stdout or ''}"
        status = _extract_http_status(combined)

        if status in (401, 403):
            return AuthCheckOutcome.DENIED

        if status == 404:
            return AuthCheckOutcome.NOT_FOUND

        return AuthCheckOutcome.TRANSIENT_ERROR
