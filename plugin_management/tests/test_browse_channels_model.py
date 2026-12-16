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

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import (
    browse_controller,
    external_plugins,
    package_installer,
    paths,
    tab_requests,
)
from plugin_management.browse_channels_model import BrowseChannelsModel
from plugin_management.browse_model import BrowsePluginsModel
from plugin_management.channels import channel_index_file, plugin_channels_preferences
from plugin_management.consts import PLUGIN_CHANNEL_URL
from plugin_management.errors import InstallError

LAB = "https://prefix.dev/lab"


@pytest.fixture
def channels_file(tmp_path, monkeypatch):
    """The added channels' file, and every cache file, under ``tmp_path``."""
    monkeypatch.setattr(paths, "plugin_index_file", lambda: tmp_path / "index.json")
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    monkeypatch.setattr(external_plugins, "workspace_channel_urls", lambda: [])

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


def _remove_with_cache(channels_file):
    """Add LAB, write its cache file, remove the channel; return the cache."""
    cache = channel_index_file(LAB)
    cache.write_text('[{"name": "lab-plugin", "version": "1.0.0"}]', encoding="utf-8")

    model = _model(channels_file)
    model.remove_channel(model.add_channel(LAB))

    return cache


def test_remove_channel_keeps_cache_while_manifest_lists_it(channels_file, monkeypatch):
    monkeypatch.setattr(
        external_plugins, "workspace_channel_urls", lambda: ["conda-forge", LAB]
    )

    assert _remove_with_cache(channels_file).exists()


def test_remove_channel_deletes_cache_when_manifest_does_not_list_it(
    channels_file, monkeypatch
):
    monkeypatch.setattr(
        external_plugins, "workspace_channel_urls", lambda: ["conda-forge"]
    )

    assert not _remove_with_cache(channels_file).exists()


def test_remove_channel_keeps_cache_when_manifest_unreadable(
    channels_file, monkeypatch, caplog
):
    def unreadable():
        raise InstallError("could not read the pixi manifest")

    monkeypatch.setattr(external_plugins, "workspace_channel_urls", unreadable)

    assert _remove_with_cache(channels_file).exists()
    assert "could not read the pixi manifest" in caplog.text


def test_workspace_channel_urls_reads_and_normalises_the_manifest(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pixi.workspace]\n"
        'channels = ["conda-forge", "https://PREFIX.dev/lab/", '
        '{ channel = "https://prefix.dev/other", priority = 1 }]\n',
        encoding="utf-8",
    )

    assert external_plugins.workspace_channel_urls(tmp_path) == [
        "conda-forge",
        LAB,
        "https://prefix.dev/other",
    ]


def test_installed_plugin_channels_appear_after_saved_without_duplicates(
    channels_file, monkeypatch
):
    saved_first = "https://prefix.dev/zebra"
    in_use_only = "https://prefix.dev/alpha"
    _model(channels_file).add_channel(saved_first)

    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {
            "alpha-plugin": "1.0.0",
            "zebra-plugin": "1.0.0",
            "public-plugin": "1.0.0",
        },
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: {
            "alpha-plugin": f"{in_use_only}/",
            "zebra-plugin": "https://PREFIX.dev/zebra",
            "public-plugin": PLUGIN_CHANNEL_URL,
            "numpy": "https://conda.anaconda.org/conda-forge",
        },
    )

    model = _model(channels_file)

    assert [tab.channel_url for tab in model.tabs] == [
        PLUGIN_CHANNEL_URL,
        saved_first,
        in_use_only,
    ]
    assert model.channel_in_use(in_use_only)
    assert not model.channel_in_use("https://prefix.dev/unused")


def test_remove_channel_message_explains_reappearance_when_in_use():
    tab = BrowsePluginsModel(channel_url=LAB, removable=True)

    unused_msg = browse_controller._remove_channel_message(tab, in_use=False)
    in_use_msg = browse_controller._remove_channel_message(tab, in_use=True)

    assert "reappear" not in unused_msg
    assert "reappear" in in_use_msg
    assert "sign in" in in_use_msg


def test_finish_install_drops_installed_plugin_from_every_loaded_tab(
    channels_file, monkeypatch
):
    model = _model(channels_file)
    other = model.add_channel(LAB)
    unloaded = model.add_channel("https://prefix.dev/unloaded")

    shared = [{"name": "shared-plugin", "version": "1.0.0"}]
    model.tabs[0].set_packages(shared, stale=False)
    other.set_packages(shared, stale=False)

    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"shared-plugin": "1.0.0"}
    )

    _controller = browse_controller.BrowseChannelsController(model=model)
    model.jobs.completed = "install"

    assert len(model.tabs[0].packages) == 1
    assert model.tabs[0].packages[0].installed is True
    assert model.tabs[0].packages[0].status_text == "Installed"
    assert len(other.packages) == 1
    assert other.packages[0].installed is True
    assert not unloaded.loaded


def test_add_channel_opens_once_without_reopen_loop(channels_file, monkeypatch):
    model = _model(channels_file)
    controller = browse_controller.BrowseChannelsController(model=model)
    seen_initial = []
    errors = []

    def fake_edit_invalid(self, view=None, kind=None):
        seen_initial.append(self.url)
        self.url = "http://prefix.dev/lab"

        return SimpleNamespace(result=True)

    monkeypatch.setattr(
        browse_controller.ChannelUrlEntry, "edit_traits", fake_edit_invalid
    )
    monkeypatch.setattr(
        browse_controller,
        "error_dialog",
        lambda **kwargs: errors.append(kwargs["message"]),
    )

    controller.add_channel(info=None)

    assert seen_initial == [""]
    assert len(errors) == 1
    assert [tab.channel_url for tab in model.tabs] == [PLUGIN_CHANNEL_URL]

    def fake_edit_valid(self, view=None, kind=None):
        self.url = "prefix.dev/lab"

        return SimpleNamespace(result=True)

    monkeypatch.setattr(
        browse_controller.ChannelUrlEntry, "edit_traits", fake_edit_valid
    )
    controller.add_channel(info=None)

    assert [tab.channel_url for tab in model.tabs] == [PLUGIN_CHANNEL_URL, LAB]


def test_token_sign_in_disables_refresh_and_is_never_dropped(
    channels_file, monkeypatch
):
    model = _model(channels_file)
    tab = model.add_channel(LAB)
    controller = browse_controller.BrowseChannelsController(model=model)

    started = []
    dispatched = []

    class _FakeThread:
        def __init__(self, target, **kwargs):
            self._target = target

        def start(self):
            started.append(self._target)

    monkeypatch.setattr(tab_requests.threading, "Thread", _FakeThread)
    monkeypatch.setattr(
        tab_requests.GUI,
        "invoke_later",
        lambda fn, *args, **kwargs: dispatched.append((fn, args, kwargs)),
    )

    tab.token = "secret-token"
    monkeypatch.setattr(
        tab,
        "do_sign_in",
        lambda tok: ([{"name": "lab-plugin", "version": "1.0"}], False),
    )

    controller._sign_in(tab)

    assert tab.signing_in is True
    assert model.selected_tab_signing_in is True

    # Refresh while signing in is ignored.
    before_threads = len(started)
    controller.refresh(info=None)
    assert len(started) == before_threads

    # Even if another request superseded the counter, sign-in still applies.
    controller._requests.request_ids[id(tab)] += 1
    started[-1]()
    fn, args, kwargs = dispatched.pop()
    fn(*args, **kwargs)

    assert tab.signing_in is False
    assert model.selected_tab_signing_in is False
    assert [p.name for p in tab.packages] == ["lab-plugin"]


@pytest.mark.parametrize("close_dialog", [True, False], ids=["closed", "removed"])
def test_token_sign_in_announces_after_browse_closes(
    channels_file, monkeypatch, close_dialog
):
    model = _model(channels_file)
    tab = model.add_channel(LAB)
    announced = []
    controller = browse_controller.BrowseChannelsController(
        model=model,
        on_credentials_changed=lambda host, *, signed_out: announced.append(
            (host, signed_out)
        ),
    )
    dispatched = []
    monkeypatch.setattr(
        tab_requests.threading,
        "Thread",
        lambda *, target, **kwargs: SimpleNamespace(start=target),
    )
    monkeypatch.setattr(
        tab_requests.GUI,
        "invoke_later",
        lambda fn, *args: dispatched.append((fn, args)),
    )
    monkeypatch.setattr(tab, "do_sign_in", lambda _token: ([{"name": "pkg"}], False))
    tab.token = "secret-token"

    controller._sign_in(tab)

    if close_dialog:
        controller.closed(info=None, is_ok=False)
    else:
        model.tabs.remove(tab)

    assert announced == []

    finish, args = dispatched.pop()
    finish(*args)

    assert announced == [("prefix.dev", False)]
    assert tab.signing_in
    assert not tab.authenticated
    assert not tab.loaded


def test_saving_tabs_preserves_channels_added_to_manifest(channels_file):
    model = _model(channels_file)

    # Simulate the installer recording a channel in a fresh preferences handle.
    external = plugin_channels_preferences(channels_file)
    external.channels_added_to_manifest = [LAB]
    external.preferences.flush()

    model.add_channel("https://prefix.dev/other")

    reloaded = plugin_channels_preferences(channels_file)
    assert reloaded.channels_added_to_manifest == [LAB]
    assert reloaded.channel_urls == ["https://prefix.dev/other"]
