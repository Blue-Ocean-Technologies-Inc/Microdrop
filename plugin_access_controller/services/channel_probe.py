# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Anonymous channel visibility probes and authenticated private-channel checks.

Anonymous classification issues a streaming GET to
``<channel>/noarch/repodata.json`` following redirects (e.g. prefix.dev 303 ->
200) and closes the connection immediately after reading the status line.
"""

# Standard library imports.
import urllib.error
import urllib.request
from enum import Enum

# Enthought library imports.
from traits.api import Callable, Float, HasTraits, Instance

# Microdrop utils imports.
from microdrop_utils.plugin_sources import normalize_channel_url

# Local imports.
from ..consts import PROBE_TIMEOUT_S
from .credential_provider import AuthCheckOutcome, PixiCredentialProvider

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class AnonymousProbeOutcome(str, Enum):
    """Result of an anonymous repodata classification probe."""

    PUBLIC = "public"
    PRIVATE = "private"
    NOT_FOUND = "not_found"
    TRANSIENT_ERROR = "transient_error"


class TransientProbeError(RuntimeError):
    """Raised when a channel probe hits a transient transport failure."""


def repodata_probe_url(channel_url):
    """Build the anonymous ``noarch/repodata.json`` URL for ``channel_url``."""
    normalized = normalize_channel_url(channel_url)

    return f"{normalized}/noarch/repodata.json"


def _default_anonymous_status(url, timeout):
    """Perform a streaming anonymous GET following redirects, closing after the
    status line. Returns an HTTP status code or raises URLError/OSError."""
    request = urllib.request.Request(
        url,
        method="GET",
        headers={"User-Agent": "MicroDrop-PluginAccessProbe/1"},
    )
    opener = urllib.request.build_opener(urllib.request.HTTPRedirectHandler())

    try:
        response = opener.open(request, timeout=timeout)

        try:
            return int(response.status)

        finally:
            response.close()

    except urllib.error.HTTPError as error:
        status = int(error.code)
        error.close()

        return status


class ChannelProbeService(HasTraits):
    """Performs anonymous visibility probes and delegates authenticated checks."""

    #: Timeout in seconds for anonymous HTTP probes.
    timeout_s = Float(PROBE_TIMEOUT_S)

    #: Injectable HTTP status fetcher ``(url, timeout) -> int`` for unit tests.
    anonymous_http_get = Callable(_default_anonymous_status)

    #: Injectable credential provider for authenticated private-channel checks.
    credential_provider = Instance(PixiCredentialProvider, ())

    def probe_anonymous(self, channel_url):
        """Classify ``channel_url`` via an anonymous streaming GET."""
        url = repodata_probe_url(channel_url)

        try:
            status = self.anonymous_http_get(url, self.timeout_s)

        except (urllib.error.URLError, TimeoutError, OSError):
            logger.debug(f"anonymous probe transient failure for {url}")

            return AnonymousProbeOutcome.TRANSIENT_ERROR

        if 200 <= status < 300:
            return AnonymousProbeOutcome.PUBLIC

        if status in (401, 403):
            return AnonymousProbeOutcome.PRIVATE

        if status == 404:
            return AnonymousProbeOutcome.NOT_FOUND

        return AnonymousProbeOutcome.TRANSIENT_ERROR

    def probe_authenticated(self, channel_url):
        """Check whether the local user can access private ``channel_url``."""
        return self.credential_provider.check_channel_access(channel_url)


__all__ = [
    "AnonymousProbeOutcome",
    "AuthCheckOutcome",
    "ChannelProbeService",
    "TransientProbeError",
    "repodata_probe_url",
]
