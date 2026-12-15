# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for Add Channel compose/split/paste parsing and ChannelUrlEntry."""

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management.browse_channels_model import ChannelUrlEntry
from plugin_management.channels import (
    DUPLICATE_CHANNEL_MESSAGE,
    EMPTY_CHANNEL_NAME_MESSAGE,
    INVALID_CHANNEL_NAME_MESSAGE,
    INVALID_OWNER_MESSAGE,
    URL_MODE_REQUIRED_MESSAGE,
    compose_prefix_dev_url,
    parse_channel_paste,
    split_prefix_dev_url,
)
from plugin_management.consts import PLUGIN_CHANNEL_URL


@pytest.mark.parametrize(
    "owner, channel, expected",
    [
        ("acme", "tools", "https://prefix.dev/acme/tools"),
        ("", "conda-forge", "https://prefix.dev/conda-forge"),
        ("acme", "", "https://prefix.dev/acme/"),
        ("", "", ""),
        (" Acme ", " MyTools ", "https://prefix.dev/Acme/MyTools"),
    ],
)
def test_compose_prefix_dev_url(owner, channel, expected):
    assert compose_prefix_dev_url(owner, channel) == expected


@pytest.mark.parametrize(
    "url, expected",
    [
        ("", ("", "")),
        ("https://prefix.dev/acme/tools", ("acme", "tools")),
        ("https://prefix.dev/channels/@acme/tools", ("acme", "tools")),
        ("https://prefix.dev/channels/@acme/tools/packages/foo", ("acme", "tools")),
        ("https://prefix.dev/@acme/tools", ("acme", "tools")),
        ("https://prefix.dev/tools", ("", "tools")),
        ("prefix.dev/acme/tools", ("acme", "tools")),
        ("https://Prefix.dev/Acme/Tools/", ("Acme", "Tools")),
        ("https://conda.anaconda.org/conda-forge", None),
        ("https://prefix.dev/a/b/c", None),
        ("https://prefix.dev/a//b", None),
        ("http://prefix.dev/acme/tools", None),
        ("https://prefix.dev:8443/acme/tools", None),
        ("https://user:S3cret@prefix.dev/acme/tools", None),
    ],
)
def test_split_prefix_dev_url(url, expected):
    assert split_prefix_dev_url(url) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("acme", {"kind": "owner", "owner": "acme"}),
        ("  Acme  ", {"kind": "owner", "owner": "Acme"}),
        ("acme/tools", {"kind": "names", "owner": "acme", "channel": "tools"}),
        ("my.org/tools", {"kind": "names", "owner": "my.org", "channel": "tools"}),
        (
            "https://prefix.dev/acme/tools",
            {"kind": "names", "owner": "acme", "channel": "tools"},
        ),
        (
            "https://prefix.dev/channels/@acme/tools",
            {"kind": "names", "owner": "acme", "channel": "tools"},
        ),
        (
            "https://prefix.dev/tools",
            {"kind": "names", "owner": "", "channel": "tools"},
        ),
        (
            "https://conda.anaconda.org/conda-forge",
            {"kind": "url", "url": "https://conda.anaconda.org/conda-forge"},
        ),
        (
            "https://user:S3cret@prefix.dev/acme/tools",
            {"kind": "url", "url": "https://user:S3cret@prefix.dev/acme/tools"},
        ),
        ("   ", None),
    ],
)
def test_parse_channel_paste(text, expected):
    assert parse_channel_paste(text) == expected


def test_entry_starts_neutral_in_names_mode():
    entry = ChannelUrlEntry()

    assert entry.mode == "names"
    assert entry.is_names_mode is True
    assert entry.is_url_mode is False
    assert entry.is_neutral is True
    assert entry.is_valid is False
    assert entry.is_error is False
    assert entry.validation_message == ""


def test_blank_owner_produces_public_channel_url():
    entry = ChannelUrlEntry()
    entry.channel_name = "conda-forge"

    assert entry.is_valid is True
    assert entry.is_error is False
    assert entry.normalized_url == "https://prefix.dev/conda-forge"


def test_empty_channel_waits_for_blur_or_submit():
    entry = ChannelUrlEntry()
    entry.owner = "acme"

    assert entry.is_neutral is True
    assert entry.is_error is False

    entry.mark_channel_blurred()

    assert entry.is_error is True
    assert entry.channel_invalid is True
    assert entry.owner_invalid is False
    assert entry.validation_message == EMPTY_CHANNEL_NAME_MESSAGE


def test_invalid_owner_and_channel_messages():
    entry = ChannelUrlEntry()
    entry.owner = "bad owner!"

    assert entry.is_error is True
    assert entry.owner_invalid is True
    assert entry.validation_message == INVALID_OWNER_MESSAGE

    entry.owner = "acme"
    entry.channel_name = "bad channel!"

    assert entry.is_error is True
    assert entry.channel_invalid is True
    assert entry.owner_invalid is False
    assert entry.validation_message == INVALID_CHANNEL_NAME_MESSAGE


def test_placeholder_owner_and_channel_messages():
    entry = ChannelUrlEntry()
    entry.owner = "<owner>"

    assert entry.is_error is True
    assert entry.owner_invalid is True
    assert entry.validation_message == "Replace <owner> with the owner name."

    entry.owner = "acme"
    entry.channel_name = "<channel>"

    assert entry.is_error is True
    assert entry.channel_invalid is True
    assert entry.validation_message == "Replace <channel> with the channel name."


def test_duplicate_detection_for_builtin_and_added_channels():
    entry = ChannelUrlEntry(existing_urls=["https://prefix.dev/acme/tools"])

    entry.channel_name = "microdrop-plugins"

    assert entry.is_duplicate is True
    assert entry.is_valid is False
    assert entry.normalized_url == PLUGIN_CHANNEL_URL
    assert entry.validation_message == DUPLICATE_CHANNEL_MESSAGE

    entry.owner = "acme"
    entry.channel_name = "tools"

    assert entry.is_duplicate is True
    assert entry.normalized_url == "https://prefix.dev/acme/tools"

    entry.switch_mode()

    assert entry.mode == "url"
    assert entry.is_duplicate is True
    assert entry.normalized_url == "https://prefix.dev/acme/tools"


def test_apply_paste_populates_fields_and_modes():
    entry = ChannelUrlEntry()

    assert entry.apply_paste("acme") is True
    assert entry.mode == "names"
    assert entry.owner == "acme"
    assert entry.channel_name == ""
    assert entry.is_neutral is True

    assert entry.apply_paste("acme/tools") is True
    assert entry.mode == "names"
    assert entry.owner == "acme"
    assert entry.channel_name == "tools"
    assert entry.is_valid is True
    assert entry.normalized_url == "https://prefix.dev/acme/tools"

    assert entry.apply_paste("https://prefix.dev/tools") is True
    assert entry.mode == "names"
    assert entry.owner == ""
    assert entry.channel_name == "tools"
    assert entry.is_valid is True

    assert entry.apply_paste("https://conda.anaconda.org/conda-forge") is True
    assert entry.mode == "url"
    assert entry.url == "https://conda.anaconda.org/conda-forge"
    assert entry.is_valid is True

    assert entry.apply_paste("https://user:S3cret@prefix.dev/lab") is True
    assert entry.mode == "url"
    assert entry.is_error is True
    assert "S3cret" not in entry.validation_message


def test_mode_switching_round_trips_and_refusals():
    entry = ChannelUrlEntry()
    entry.owner = "acme"
    entry.channel_name = "tools"

    assert entry.switch_mode() is True
    assert entry.mode == "url"
    assert entry.url == "https://prefix.dev/acme/tools"

    assert entry.switch_mode() is True
    assert entry.mode == "names"
    assert entry.owner == "acme"
    assert entry.channel_name == "tools"

    # Ownerless round trip.
    entry.owner = ""
    entry.channel_name = "tools"
    assert entry.switch_mode() is True
    assert entry.url == "https://prefix.dev/tools"
    assert entry.switch_mode() is True
    assert entry.owner == ""
    assert entry.channel_name == "tools"

    # Incomplete draft preserved Names -> URL.
    entry.owner = "acme"
    entry.channel_name = ""
    assert entry.switch_mode() is True
    assert entry.url == "https://prefix.dev/acme/"

    # Website URL splits cleanly URL -> Names.
    entry.url = "https://prefix.dev/channels/@acme/tools"
    assert entry.switch_mode() is True
    assert entry.mode == "names"
    assert entry.owner == "acme"
    assert entry.channel_name == "tools"

    # Other host stays in URL mode with inline explanation.
    entry.switch_mode()
    other = "https://conda.anaconda.org/conda-forge"
    entry.url = other

    assert entry.switch_mode() is False
    assert entry.mode == "url"
    assert entry.url == other
    assert entry.mode_switch_message == URL_MODE_REQUIRED_MESSAGE
    assert entry.validation_message == URL_MODE_REQUIRED_MESSAGE
    assert entry.is_valid is True

    # Editing clears the mode-switch message.
    entry.url = "https://conda.anaconda.org/bioconda"
    assert entry.mode_switch_message == ""

    # Unrepresentable prefix.dev path stays in URL mode.
    entry.url = "https://prefix.dev/a/b/c"
    assert entry.switch_mode() is False
    assert entry.mode == "url"
    assert entry.mode_switch_message == URL_MODE_REQUIRED_MESSAGE
