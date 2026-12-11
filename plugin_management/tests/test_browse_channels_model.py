# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the Browse Plugins channel tabs and their saved list."""

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import manage_model, package_installer, paths
from plugin_management.browse_channels_model import BrowseChannelsModel
from plugin_management.channels import channel_index_file, plugin_channels_preferences

LAB = "https://prefix.dev/lab"


@pytest.fixture
def channels_file(tmp_path, monkeypatch):
    """The added channels' file, and every cache file, under ``tmp_path``."""
    monkeypatch.setattr(paths, "plugin_index_file", lambda: tmp_path / "index.json")
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    monkeypatch.setattr(manage_model, "_installed_channels_cache", None)

    return tmp_path / "plugin_channels.ini"


def _model(channels_file):
    return BrowseChannelsModel(preferences=plugin_channels_preferences(channels_file))


def _saved(channels_file):
    return plugin_channels_preferences(channels_file).channel_urls


def test_no_saved_channels_gives_only_the_public_tab(channels_file):
    model = _model(channels_file)

    assert [tab.title for tab in model.tabs] == ["MicroDrop"]
    assert model.selected_tab is model.tabs[0]
    assert not model.tabs[0].removable


def test_saved_channels_come_back_as_removable_tabs(channels_file):
    _model(channels_file).add_channel(LAB)

    model = _model(channels_file)

    assert [tab.title for tab in model.tabs] == ["MicroDrop", "lab"]
    assert model.tabs[1].removable and model.tabs[1].channel_url == LAB


def test_add_channel_saves_normalised_url_and_selects_it(channels_file):
    model = _model(channels_file)

    tab = model.add_channel("https://prefix.dev/lab/")

    assert _saved(channels_file) == [LAB]
    assert model.selected_tab is tab


def test_add_duplicate_raises_and_saves_nothing(channels_file):
    model = _model(channels_file)
    model.add_channel(LAB)

    with pytest.raises(ValueError, match="already added"):
        model.add_channel("https://PREFIX.dev/lab/")

    assert _saved(channels_file) == [LAB]
    assert len(model.tabs) == 2


def test_remove_channel_forgets_it_but_not_the_public_tab(channels_file):
    model = _model(channels_file)
    tab = model.add_channel(LAB)

    model.remove_channel(tab)
    model.remove_channel(model.tabs[0])

    assert _saved(channels_file) == []
    assert [t.title for t in model.tabs] == ["MicroDrop"]
    assert model.selected_tab is model.tabs[0]


def test_token_is_never_saved(channels_file):
    model = _model(channels_file)
    tab = model.add_channel(LAB)
    tab.token = "s3cret"

    model.add_channel("https://prefix.dev/other")

    assert "s3cret" not in channels_file.read_text(encoding="utf-8")


def test_remove_channel_keeps_cache_while_plugin_installed_from_it(
    channels_file, monkeypatch
):
    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"lab_plugin": "1.0.0"}
    )
    monkeypatch.setattr(manage_model, "_installed_channels_cache", {"lab-plugin": LAB})
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: pytest.fail(
            "must not run pixi list when session cache exists"
        ),
    )
    cache = channel_index_file(LAB)
    cache.write_text('[{"name": "lab-plugin", "version": "1.0.0"}]', encoding="utf-8")

    model = _model(channels_file)
    tab = model.add_channel(LAB)
    settled = model.remove_channel(tab)

    assert settled is True
    assert cache.exists()


def test_remove_channel_deletes_cache_when_no_plugin_installed_from_it(
    channels_file, monkeypatch
):
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    cache = channel_index_file(LAB)
    cache.write_text('[{"name": "lab-plugin", "version": "1.0.0"}]', encoding="utf-8")

    model = _model(channels_file)
    tab = model.add_channel(LAB)
    settled = model.remove_channel(tab)

    assert settled is True
    assert not cache.exists()


def test_remove_channel_defers_cache_check_without_session_cache(
    channels_file, monkeypatch
):
    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"other_plugin": "1.0.0"}
    )
    calls = []
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: (
            calls.append(cwd) or {"other-plugin": "https://prefix.dev/other"}
        ),
    )
    cache = channel_index_file(LAB)
    cache.write_text('[{"name": "lab-plugin", "version": "1.0.0"}]', encoding="utf-8")

    model = _model(channels_file)
    tab = model.add_channel(LAB)
    settled = model.remove_channel(tab)

    assert settled is False
    assert calls == []
    assert cache.exists()

    installed = model.fetch_installed_channels()
    assert model.drop_channel_cache_if_unused(LAB, installed) is True
    assert not cache.exists()
