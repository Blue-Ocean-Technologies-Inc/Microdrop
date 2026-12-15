# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the channel URL rules and the saved channel list."""

# Standard library imports.
import hashlib

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import paths
from plugin_management.channels import (
    channel_access_host,
    channel_access_status,
    channel_host,
    channel_index_file,
    channel_name,
    normalize_channel_url,
    plugin_channels_preferences,
    validate_channel_url,
)
from plugin_management.consts import PLUGIN_CHANNEL_URL


def test_normalise_strips_slash_and_lowercases_host_only():
    assert (
        normalize_channel_url(" https://Prefix.dev/Lab-Plugins/ ")
        == "https://prefix.dev/Lab-Plugins"
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://prefix.dev/channels/@vigne-hub/private-plugins",
        "https://prefix.dev/channels/@vigne-hub/private-plugins/",
        "https://prefix.dev/channels/@vigne-hub/private-plugins/packages/heater",
        "https://Prefix.dev/@vigne-hub/private-plugins",
        "https://prefix.dev/vigne-hub/private-plugins/",
    ],
)
def test_prefix_dev_website_page_becomes_the_conda_url(url):
    expected = "https://prefix.dev/vigne-hub/private-plugins"

    assert normalize_channel_url(url) == expected
    assert validate_channel_url(url, []) == expected


def test_website_page_paths_are_kept_on_other_hosts():
    url = "https://conda.example.org/channels/@lab/plugins"

    assert normalize_channel_url(url) == url


def test_website_page_duplicates_an_added_channel():
    with pytest.raises(ValueError, match="already added"):
        validate_channel_url(
            "https://prefix.dev/channels/@lab/plugins",
            ["https://prefix.dev/lab/plugins"],
        )


@pytest.mark.parametrize(
    "url, expected",
    [
        ("prefix.dev/lab", "https://prefix.dev/lab"),
        ("prefix.dev/owner/channel", "https://prefix.dev/owner/channel"),
        (
            "prefix.dev/channels/@owner/channel",
            "https://prefix.dev/owner/channel",
        ),
        ("https://prefix.dev/lab?token=S3cret", "https://prefix.dev/lab"),
        ("https://prefix.dev/lab#section", "https://prefix.dev/lab"),
        ("https://prefix.dev/lab?a=1#frag", "https://prefix.dev/lab"),
    ],
)
def test_validate_assumes_https_and_drops_query_and_fragment(url, expected):
    assert normalize_channel_url(url) == expected
    assert validate_channel_url(url, []) == expected


def test_normalise_leaves_bare_channel_name_unchanged():
    assert normalize_channel_url("conda-forge") == "conda-forge"


@pytest.mark.parametrize(
    "url",
    [
        "conda-forge",
        "ftp://prefix.dev/lab",
        "http://prefix.dev/lab",
        "https://prefix.dev",
        "https:///lab",
        "/lab",
    ],
)
def test_validate_rejects_non_channel_urls(url):
    with pytest.raises(ValueError, match="Enter an https channel URL"):
        validate_channel_url(url, [])


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://prefix.dev/vigne-hub/tools", "https://prefix.dev/vigne-hub/tools"),
        (
            "https://prefix.dev/channels/@acme/tools",
            "https://prefix.dev/acme/tools",
        ),
        (
            "https://prefix.dev/owner_1/my.channel-2",
            "https://prefix.dev/owner_1/my.channel-2",
        ),
    ],
)
def test_validate_accepts_valid_segment_forms(url, expected):
    assert validate_channel_url(url, []) == expected


@pytest.mark.parametrize(
    "url, placeholder",
    [
        ("https://prefix.dev/vigne-hub/<channel>", "<channel>"),
        ("https://prefix.dev/channels/@acme/<my-channel>", "<my-channel>"),
        ("https://prefix.dev/<owner>/tools", "<owner>"),
    ],
)
def test_validate_rejects_placeholder_segments(url, placeholder):
    with pytest.raises(
        ValueError, match=f"Replace {placeholder} with the channel's name"
    ):
        validate_channel_url(url, [])


@pytest.mark.parametrize(
    "url, bad_part",
    [
        ("https://prefix.dev/vigne-hub/my channel", "my channel"),
        ("https://prefix.dev/my owner/tools", "my owner"),
        ("https://prefix.dev/vigne-hub/tools!", "tools!"),
        ("https://prefix.dev/vigne-hub/<broken", "<broken"),
    ],
)
def test_validate_rejects_invalid_segment_characters(url, bad_part):
    with pytest.raises(ValueError, match=bad_part):
        validate_channel_url(url, [])


@pytest.mark.parametrize(
    "url",
    [
        "https://prefix.dev/vigne-hub//tools",
        "https://prefix.dev//tools",
    ],
)
def test_validate_rejects_empty_path_segments(url):
    with pytest.raises(ValueError, match="empty segment"):
        validate_channel_url(url, [])


@pytest.mark.parametrize(
    "url",
    [
        "https://user:S3cret@prefix.dev/lab",
        "https://S3cret@prefix.dev/lab",
        "user:S3cret@prefix.dev/lab",
        "https://conda.anaconda.org/t/S3cret/lab",
        "conda.anaconda.org/t/S3cret/lab",
        "https://conda.anaconda.org/t/S3cret/owner/lab",
        "http://user:S3cret@prefix.dev/lab",
    ],
)
def test_validate_rejects_credentials_without_echoing_them(url):
    with pytest.raises(ValueError, match="bare channel URL") as refused:
        validate_channel_url(url, [])

    assert "S3cret" not in str(refused.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://prefix.dev/t",
        "https://prefix.dev/t/lab",
        "https://prefix.dev/owner/t",
        "https://prefix.dev/owner/t/lab",
    ],
)
def test_validate_accepts_t_outside_anaconda_token_position(url):
    assert validate_channel_url(url, []) == url


def test_validate_returns_the_normalised_url():
    assert (
        validate_channel_url("https://Prefix.dev/lab/", []) == "https://prefix.dev/lab"
    )


def test_validate_rejects_duplicates_after_normalising():
    with pytest.raises(ValueError, match="already added"):
        validate_channel_url("https://PREFIX.dev/lab/", ["https://prefix.dev/lab"])

    with pytest.raises(ValueError, match="already added"):
        validate_channel_url(PLUGIN_CHANNEL_URL + "/", [])


def test_channel_name_and_host():
    assert channel_name("https://prefix.dev/lab-plugins") == "lab-plugins"
    assert channel_host("https://prefix.dev/lab-plugins") == "prefix.dev"


def test_channel_urls_round_trip_through_their_own_file(tmp_path):
    file = tmp_path / "plugin_channels.ini"
    preferences = plugin_channels_preferences(file)

    preferences.channel_urls = ["https://prefix.dev/a", "https://prefix.dev/b"]
    preferences.preferences.flush()

    assert plugin_channels_preferences(file).channel_urls == [
        "https://prefix.dev/a",
        "https://prefix.dev/b",
    ]


def test_missing_file_means_no_added_channels(tmp_path):
    assert plugin_channels_preferences(tmp_path / "none.ini").channel_urls == []


@pytest.mark.parametrize(
    "message, status",
    [
        (
            "HTTP status client error (401 Unauthorized) for url "
            "(https://prefix.dev/lab/noarch/repodata.json)",
            401,
        ),
        ("HTTP status client error (403 Forbidden) for url (...)", 403),
        ("HTTP status client error (404 Not Found) for url (...)", 404),
        ("HTTP status client error (403\n  │   Forbidden) for url (...)", 403),
        ("error sending request for url (...): dns error", None),
    ],
)
def test_channel_access_status(message, status):
    assert channel_access_status(message) == status


@pytest.mark.parametrize(
    "message, host",
    [
        (
            "HTTP status client error (401 Unauthorized) for url "
            "(https://prefix.dev/lab/noarch/repodata.json)",
            "prefix.dev",
        ),
        (
            "HTTP status client error (403 Forbidden) for url\n"
            "  │   (https://prefix.dev\n  │   /lab/noarch/repodata.json)",
            "prefix.dev",
        ),
        ("HTTP status client error (403 Forbidden)", ""),
    ],
)
def test_channel_access_host(message, host):
    assert channel_access_host(message) == host


def test_public_channel_keeps_plugin_index_json(tmp_path, monkeypatch):
    monkeypatch.setattr(
        paths, "plugin_index_file", lambda: tmp_path / "plugin_index.json"
    )
    lab = "https://prefix.dev/lab"
    digest = hashlib.sha1(lab.encode("utf-8")).hexdigest()[:8]

    assert (
        channel_index_file(PLUGIN_CHANNEL_URL + "/") == tmp_path / "plugin_index.json"
    )
    assert (
        channel_index_file(lab)
        == tmp_path / f"plugin_index_prefix_dev_lab_{digest}.json"
    )


def test_similar_channel_urls_get_distinct_cache_files(tmp_path, monkeypatch):
    monkeypatch.setattr(
        paths, "plugin_index_file", lambda: tmp_path / "plugin_index.json"
    )

    dashed = channel_index_file("https://prefix.dev/lab-tools")
    slashed = channel_index_file("https://prefix.dev/lab/tools")

    assert dashed != slashed
    assert dashed.name.startswith("plugin_index_prefix_dev_lab_tools_")
    assert slashed.name.startswith("plugin_index_prefix_dev_lab_tools_")
