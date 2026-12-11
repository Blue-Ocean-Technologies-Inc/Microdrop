# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Conda channels Browse Plugins lists besides the public one.

URL rules (normalise, validate, name, host) and the user's added channels,
saved as a list of URLs in their own preferences file. Qt-free, no
subprocess. An access token is never part of anything here.
"""

# Standard library imports.
from urllib.parse import urlsplit, urlunsplit

# Enthought library imports.
from apptools.preferences.api import Preferences, PreferencesHelper
from traits.api import List, Str

# Local imports.
from . import paths
from .consts import PLUGIN_CHANNEL_URL, PLUGIN_CHANNELS_PREFERENCES_PATH

#: Why a typed channel URL was refused.
INVALID_CHANNEL_URL_MESSAGE = (
    "Enter an http(s) channel URL, e.g. https://prefix.dev/my-channel."
)
DUPLICATE_CHANNEL_MESSAGE = "This channel is already added."


def normalize_channel_url(url):
    """``url`` without surrounding whitespace or trailing slashes, with its
    scheme and host lowercased (the path keeps its case)."""
    parts = urlsplit(url.strip())

    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/"),
            parts.query,
            parts.fragment,
        )
    )


def validate_channel_url(url, existing):
    """Return ``url`` normalised, or raise ValueError when it is not an
    http(s) channel URL or names the public channel or one of ``existing``.
    """
    normalized = normalize_channel_url(url)
    parts = urlsplit(normalized)

    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(INVALID_CHANNEL_URL_MESSAGE)

    if not channel_name(normalized):
        raise ValueError(INVALID_CHANNEL_URL_MESSAGE)

    taken = {normalize_channel_url(other) for other in (PLUGIN_CHANNEL_URL, *existing)}

    if normalized in taken:
        raise ValueError(DUPLICATE_CHANNEL_MESSAGE)

    return normalized


def channel_name(url):
    """The last non-empty path segment of ``url`` — the channel's name."""
    segments = [segment for segment in urlsplit(url).path.split("/") if segment]

    return segments[-1] if segments else ""


def channel_host(url):
    """The host ``pixi auth`` stores the channel's credential under."""
    return urlsplit(url).hostname or ""


class PluginChannelsPreferences(PreferencesHelper):
    """The user's added channels, on whichever preferences node given."""

    preferences_path = PLUGIN_CHANNELS_PREFERENCES_PATH

    #: Added channel URLs (normalised), in tab order.
    channel_urls = List(Str)


def plugin_channels_preferences(filename=None):
    """Return the added channels as saved now, on their own file
    (``paths.plugin_channels_file`` unless ``filename`` is given). A missing
    file means none; flushing the returned helper's ``preferences`` saves.
    """
    preferences = Preferences(filename=str(filename or paths.plugin_channels_file()))

    return PluginChannelsPreferences(preferences=preferences)
