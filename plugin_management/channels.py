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
import hashlib
import re
from urllib.parse import urlsplit, urlunsplit

# Enthought library imports.
from apptools.preferences.api import Preferences, PreferencesHelper
from traits.api import List, Str

# Microdrop utils imports.
from microdrop_utils.environment_update import (
    HTTP_ACCESS_STATUS_RE,
    HTTP_ACCESS_URL_RE,
)

# Local imports.
from . import paths
from .consts import (
    CHANNEL_URL_EXAMPLE,
    PLUGIN_CHANNEL_URL,
    PLUGIN_CHANNELS_PREFERENCES_PATH,
    PREFIX_DEV_HOST,
)

#: Why a typed channel URL was refused.
INVALID_CHANNEL_URL_MESSAGE = f"Enter an https channel URL, e.g. {CHANNEL_URL_EXAMPLE}."
CREDENTIALS_IN_CHANNEL_URL_MESSAGE = (
    "A channel URL cannot carry a token, user name or password, which would "
    "be saved in plain text. Add the bare channel URL, e.g. "
    f"{CHANNEL_URL_EXAMPLE}, and paste the token when the channel's "
    "tab asks for it."
)
DUPLICATE_CHANNEL_MESSAGE = "This channel is already added."
URL_MODE_REQUIRED_MESSAGE = "This address requires full URL entry."
EMPTY_CHANNEL_NAME_MESSAGE = "Enter a channel name."
INVALID_OWNER_MESSAGE = (
    "Owner can contain only letters, numbers, dots, hyphens and underscores."
)
INVALID_CHANNEL_NAME_MESSAGE = (
    "Channel can contain only letters, numbers, dots, hyphens and underscores."
)
CHANNEL_RECOGNISED_MESSAGE = "Channel address recognised"

#: The path of a prefix.dev website page of a namespaced channel, e.g.
#: ``/channels/@owner/channel/packages/name`` or ``/@owner/channel``; its
#: conda URL path is ``/owner/channel``.
_PREFIX_DEV_WEBSITE_PATH = re.compile(r"^/(?:channels/)?@([^/]+)/([^/]+)(?:/.*)?$")

#: Allowed characters in a channel owner or name path segment.
_VALID_CHANNEL_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")

#: A placeholder segment such as ``<channel>`` or ``<owner>``.
_PLACEHOLDER_SEGMENT = re.compile(r"^<[^<>]+>$")


def _validate_path_segments(path):
    """Refuse empty, placeholder, or invalid channel path segments."""
    segments = path[1:].split("/") if path.startswith("/") else path.split("/")

    for segment in segments:
        if not segment:
            raise ValueError("Channel path has an empty segment.")

        if _PLACEHOLDER_SEGMENT.match(segment):
            raise ValueError(f"Replace {segment} with the channel's name")

        if not _VALID_CHANNEL_SEGMENT.match(segment):
            raise ValueError(f"Invalid channel path segment '{segment}'.")


def _with_default_scheme(url):
    """Assume ``https://`` for a host/path typed without a scheme, leaving
    explicit schemes and bare channel names like ``conda-forge`` untouched."""
    if "://" in url or "/" not in url or url.startswith("/"):
        return url

    return f"https://{url}"


def normalize_channel_url(url):
    """``url`` without surrounding whitespace, query string, fragment or
    trailing slashes, with ``https://`` assumed when a host/path has no scheme
    and its scheme and host lowercased (the path keeps its case). A prefix.dev
    website page of a channel becomes the channel's conda URL."""
    parts = urlsplit(_with_default_scheme(url.strip()))
    host = parts.netloc.lower()
    path = parts.path.rstrip("/")
    website_page = (
        _PREFIX_DEV_WEBSITE_PATH.match(path) if host == PREFIX_DEV_HOST else None
    )

    if website_page:
        owner, channel = website_page.groups()
        path = f"/{owner}/{channel}"

    return urlunsplit((parts.scheme.lower(), host, path, "", ""))


def _carries_credentials(url):
    """True when ``url`` has user info or an anaconda-style
    ``/t/<token>/<channel...>`` path — places a secret hides."""
    parts = urlsplit(_with_default_scheme(url.strip()))
    segments = [segment for segment in parts.path.split("/") if segment]
    token_path = len(segments) >= 3 and segments[0] == "t"

    return "@" in parts.netloc or token_path


def validate_channel_url(url, existing):
    """Return ``url`` normalised, or raise ValueError when it is not a bare
    https channel URL or names the public channel or one of ``existing``.
    Credentials are refused before anything is lowercased, and no message
    repeats the URL."""
    if _carries_credentials(url.strip()):
        raise ValueError(CREDENTIALS_IN_CHANNEL_URL_MESSAGE)

    normalized = normalize_channel_url(url)
    parts = urlsplit(normalized)

    if parts.scheme != "https" or not parts.hostname:
        raise ValueError(INVALID_CHANNEL_URL_MESSAGE)

    if not channel_name(normalized):
        raise ValueError(INVALID_CHANNEL_URL_MESSAGE)

    _validate_path_segments(parts.path)

    taken = {normalize_channel_url(other) for other in (PLUGIN_CHANNEL_URL, *existing)}

    if normalized in taken:
        raise ValueError(DUPLICATE_CHANNEL_MESSAGE)

    return normalized


def validate_channel_segment(value, *, role):
    """Validate one owner or channel name segment, raising ValueError with a
    field-specific message on placeholders or invalid characters."""
    if _PLACEHOLDER_SEGMENT.match(value):
        noun = "owner name" if role == "owner" else "channel name"

        raise ValueError(f"Replace {value} with the {noun}.")

    if not _VALID_CHANNEL_SEGMENT.match(value):
        message = (
            INVALID_OWNER_MESSAGE if role == "owner" else INVALID_CHANNEL_NAME_MESSAGE
        )

        raise ValueError(message)


def compose_prefix_dev_url(owner, channel):
    """Compose a ``https://prefix.dev/...`` URL from optional ``owner`` and
    ``channel`` names, preserving path case and incomplete drafts."""
    clean_owner = (owner or "").strip()
    clean_channel = (channel or "").strip()

    if not clean_owner and not clean_channel:
        return ""

    if clean_owner and clean_channel:
        return f"https://{PREFIX_DEV_HOST}/{clean_owner}/{clean_channel}"

    if clean_owner:
        return f"https://{PREFIX_DEV_HOST}/{clean_owner}/"

    return f"https://{PREFIX_DEV_HOST}/{clean_channel}"


def split_prefix_dev_url(url):
    """Split a representable ``prefix.dev`` URL into ``(owner, channel)``, or
    return ``None`` when ``url`` targets another host, carries credentials, or
    has a path that cannot be represented in Names mode."""
    raw = (url or "").strip()

    if not raw:
        return ("", "")

    if _carries_credentials(raw):
        return None

    normalized = normalize_channel_url(raw)
    parts = urlsplit(normalized)

    if (
        parts.scheme != "https"
        or parts.hostname != PREFIX_DEV_HOST
        or parts.port is not None
    ):
        return None

    path = parts.path

    if not path or path == "/":
        return ("", "")

    segments = path[1:].split("/")

    if any(not segment for segment in segments):
        return None

    if len(segments) == 1:
        return ("", segments[0])

    if len(segments) == 2:
        return (segments[0], segments[1])

    return None


def parse_channel_paste(text):
    """Parse pasted text for the Add Channel dialog.

    Returns ``None`` for blank input, or a dict describing how to populate the
    form: ``{"kind": "owner", "owner": ...}``,
    ``{"kind": "names", "owner": ..., "channel": ...}``, or
    ``{"kind": "url", "url": ...}``.
    """
    raw = (text or "").strip()

    if not raw:
        return None

    if _carries_credentials(raw):
        return {"kind": "url", "url": raw}

    if "://" in raw:
        split = split_prefix_dev_url(raw)

        if split is not None and (split[0] or split[1]):
            return {"kind": "names", "owner": split[0], "channel": split[1]}

        return {"kind": "url", "url": raw}

    lower = raw.lower()

    if lower == PREFIX_DEV_HOST or lower.startswith(f"{PREFIX_DEV_HOST}/"):
        split = split_prefix_dev_url(raw)

        if split is not None and (split[0] or split[1]):
            return {"kind": "names", "owner": split[0], "channel": split[1]}

        return {"kind": "url", "url": raw}

    if "/" not in raw:
        return {"kind": "owner", "owner": raw}

    segments = raw.split("/")

    if (
        len(segments) == 2
        and all(segments)
        and "?" not in raw
        and "#" not in raw
        and ":" not in segments[0]
    ):
        return {"kind": "names", "owner": segments[0], "channel": segments[1]}

    return {"kind": "url", "url": raw}


def channel_name(url):
    """The last non-empty path segment of ``url`` — the channel's name."""
    segments = [segment for segment in urlsplit(url).path.split("/") if segment]

    return segments[-1] if segments else ""


def channel_host(url):
    """The host ``pixi auth`` stores the channel's credential under."""
    return urlsplit(url).hostname or ""


def channel_access_status(message):
    """The HTTP status (401, 403 or 404) pixi reported in ``message`` for a
    refused channel request, or None when it reported something else."""
    match = HTTP_ACCESS_STATUS_RE.search(message)

    return int(match.group(1)) if match else None


def channel_access_url(message):
    """The URL pixi reported in ``message`` (``for url (...)``), unwrapped
    across line gutters, or "" when no URL is present."""
    match = HTTP_ACCESS_URL_RE.search(message)

    if not match:
        return ""

    return re.sub(r"[\s│]+", "", match.group(1))


def channel_access_host(message):
    """The host of the URL pixi reported in ``message`` (``for url (...)``),
    or "" when no URL is present."""
    url = channel_access_url(message)

    return channel_host(url) if url else ""


def channel_index_file(channel_url):
    """The cache file of ``channel_url``'s last fetched package list. The
    public channel keeps ``plugin_index.json``, which the launch update check
    compares against; every other channel gets a file of its own."""
    normalized = normalize_channel_url(channel_url)
    public_index = paths.plugin_index_file()

    if normalized == normalize_channel_url(PLUGIN_CHANNEL_URL):
        return public_index

    without_scheme = normalized.split("://", 1)[-1]
    slug = re.sub(r"[^A-Za-z0-9]+", "_", without_scheme).strip("_")
    digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:8]

    return public_index.with_name(f"plugin_index_{slug}_{digest}.json")


class PluginChannelsPreferences(PreferencesHelper):
    """The user's added channels, on whichever preferences node given."""

    preferences_path = PLUGIN_CHANNELS_PREFERENCES_PATH

    #: Added channel URLs (normalised), in tab order.
    channel_urls = List(Str)

    #: Non-public channel URLs (normalised) MicroDrop added to the workspace
    #: manifest, kept until removed so a failed removal can be retried.
    channels_added_to_manifest = List(Str)


def plugin_channels_preferences(filename=None):
    """Return the added channels as saved now, on their own file
    (``paths.plugin_channels_file`` unless ``filename`` is given). A missing
    file means none; flushing the returned helper's ``preferences`` saves.
    """
    preferences = Preferences(filename=str(filename or paths.plugin_channels_file()))

    return PluginChannelsPreferences(preferences=preferences)
