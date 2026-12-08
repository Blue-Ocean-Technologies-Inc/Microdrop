# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Coloured experiment tags as plain data: an experiment's tags are a list
of ``(name, colour)`` tuples, the reusable catalogue a ``{name: colour}``
dict, every colour a "#rrggbb" hex string. Parsing, merging and retagging
them, and the text colour that reads on a tag. Qt-free."""

# Standard library imports.
import json
import re

# Local imports.
from .consts import (
    TAG_COLOR_KEY,
    TAG_COLOR_PALETTE,
    TAG_FALLBACK_COLOR,
    TAG_NAME_KEY,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: A tag colour as stored: "#" and six hex digits.
TAG_COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")

#: Relative luminance above which black text reads better than white on a
#: colour (where the two contrast ratios cross, per WCAG).
DARK_TEXT_LUMINANCE = 0.179


def tag_color(value):
    """``value`` as a tag colour (lower-case hex); TAG_FALLBACK_COLOR when
    it is not one."""
    if isinstance(value, str) and TAG_COLOR_PATTERN.fullmatch(value):
        return value.lower()

    return TAG_FALLBACK_COLOR


def parse_tags(value):
    """The sidecar's tags ``value`` (``[{name, color}, ...]``) as ``[(name,
    colour), ...]``; entries without a name are skipped, and a repeated
    name keeps its first entry."""
    if not isinstance(value, list):
        return []

    tags = {}

    for entry in value:
        if not isinstance(entry, dict):
            continue

        name = entry.get(TAG_NAME_KEY)

        if isinstance(name, str) and name.strip() and name.strip() not in tags:
            tags[name.strip()] = tag_color(entry.get(TAG_COLOR_KEY))

    return list(tags.items())


def tags_to_json(tags):
    """``[(name, colour), ...]`` as the sidecar stores them."""
    return [{TAG_NAME_KEY: name, TAG_COLOR_KEY: color} for name, color in tags]


def parse_catalogue(text):
    """The catalogue saved as JSON ``text`` in the preferences; ``{}`` when
    there is none or it is unreadable."""
    if not text:
        return {}

    try:
        value = json.loads(text)
    except ValueError as error:
        logger.warning(f"Unreadable tag catalogue in the preferences ignored: {error}")

        return {}

    if not isinstance(value, dict):
        return {}

    return {
        name.strip(): tag_color(color)
        for name, color in value.items()
        if isinstance(name, str) and name.strip()
    }


def catalogue_to_json(catalogue):
    """The catalogue as JSON text, for the preferences."""
    return json.dumps(catalogue, sort_keys=True)


def merge_into_catalogue(catalogue, tags):
    """``catalogue`` with the ``tags`` it lacks added; a tag already in it
    keeps the catalogue's colour (the first one seen)."""
    merged = dict(catalogue)

    for name, color in tags:
        merged.setdefault(name, color)

    return merged


def replace_tag(tags, name, replacement=None):
    """``tags`` with the tag called ``name`` replaced by the ``(name,
    colour)`` ``replacement`` in its place, or dropped when that is None.
    Another tag of the replacement's name is dropped, so no name repeats."""
    replaced = []

    for tag in tags:
        if tag[0] == name:
            if replacement is not None:
                replaced.append(tuple(replacement))
        elif replacement is None or tag[0] != replacement[0]:
            replaced.append(tag)

    return replaced


def tag_names(tags):
    """The names of ``tags``, in order."""
    return [name for name, _color in tags]


def carries_all_tags(tags, required_names):
    """Whether ``tags`` include every one of ``required_names``."""
    return set(required_names) <= set(tag_names(tags))


def next_tag_color(catalogue):
    """The palette colour a new tag starts with: the next in turn after
    those the catalogue has used."""
    return TAG_COLOR_PALETTE[len(catalogue) % len(TAG_COLOR_PALETTE)]


def readable_text_color(color):
    """Black or white, whichever reads better on the hex ``color``."""
    channels = [
        int(tag_color(color)[index : index + 2], 16) / 255 for index in (1, 3, 5)
    ]
    red, green, blue = [
        channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue

    return "#000000" if luminance > DARK_TEXT_LUMINANCE else "#ffffff"
