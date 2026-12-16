# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for BrowsePluginsModel fetch/fallback and row building."""

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import browse_model, channel_auth, package_installer
from plugin_management.consts import (
    CHANNEL_ACCOUNT_REJECTED_MESSAGE,
    CHANNEL_BROWSER_SIGN_IN_MESSAGE,
    CHANNEL_SIGN_IN_MESSAGE,
    CHANNEL_TOKEN_REJECTED_MESSAGE,
)
from plugin_management.errors import (
    ChannelAccessError,
    ChannelNotFoundError,
    InstallError,
)

# Microdrop utils imports.
from microdrop_utils.threaded_progress import CancelHandle


def test_fetch_data_success(monkeypatch):
    pkgs = [{"name": "a", "version": "1.0"}]
    monkeypatch.setattr(package_installer, "search_channel", lambda url: pkgs)
    model = browse_model.BrowsePluginsModel()
    data, stale = model.fetch_data()
    assert data == pkgs
    assert stale is False


def test_fetch_data_falls_back_to_cache(monkeypatch):
    def boom(url):
        raise InstallError("offline")

    monkeypatch.setattr(package_installer, "search_channel", boom)
    monkeypatch.setattr(
        package_installer,
        "read_cached_index",
        lambda url=None: [{"name": "a", "version": "1.0"}],
    )
    model = browse_model.BrowsePluginsModel()
    data, stale = model.fetch_data()
    assert data[0]["name"] == "a"
    assert stale is True


def test_set_packages_dedupes_to_latest():
    model = browse_model.BrowsePluginsModel()
    model.set_packages(
        [{"name": "a", "version": "0.1.0"}, {"name": "a", "version": "0.2.0"}], False
    )
    assert len(model.packages) == 1
    assert model.packages[0].version == "0.2.0"
    assert model.stale is False


def test_drop_installed_removes_the_row_without_refetching(monkeypatch):
    """After an install the channel offers exactly what it did before — only
    the installed set changed. Rebuilding the rows must not re-fetch."""
    fetches = []
    monkeypatch.setattr(
        package_installer, "search_channel", lambda url: fetches.append(url)
    )
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    model = browse_model.BrowsePluginsModel()
    model.set_packages(
        [{"name": "a", "version": "1.0"}, {"name": "b", "version": "2.0"}], False
    )
    assert [p.name for p in model.packages] == ["a", "b"]

    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"a": "1.0"}
    )
    model.drop_installed()

    assert [p.name for p in model.packages] == ["a", "b"]
    by_name = {p.name: p for p in model.packages}
    assert by_name["a"].installed is True
    assert by_name["a"].status_text == "Installed"
    assert by_name["b"].installed is False
    assert fetches == []  # no network round-trip


def test_drop_installed_clears_a_selection_whose_row_is_gone(monkeypatch):
    """The details pane must not keep describing a package that just left."""
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    model = browse_model.BrowsePluginsModel()
    model.set_packages([{"name": "a", "version": "1.0"}], False)
    model.selected = model.packages[0]
    assert model.details_text

    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"a": "1.0"}
    )
    model.drop_installed()

    assert model.selected is not None
    assert model.selected.installed is True
    assert model.can_install_selection is False


def test_drop_installed_keeps_an_unaffected_selection(monkeypatch):
    """Installing one package must not clear a selection on a different row."""
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    model = browse_model.BrowsePluginsModel()
    model.set_packages(
        [{"name": "a", "version": "1.0"}, {"name": "b", "version": "2.0"}], False
    )
    model.selected = [p for p in model.packages if p.name == "b"][0]

    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"a": "1.0"}
    )
    model.drop_installed()

    assert model.selected is not None
    assert model.selected.name == "b"


# --- channel tabs ---

LAB = "https://prefix.dev/lab"
SELF_HOSTED = "https://conda.example.org/lab"


def _refuse(status):
    def search(url, *, env=None):
        raise ChannelAccessError("refused", status)

    return search


def test_public_tab_title_is_microdrop():
    assert browse_model.BrowsePluginsModel().title == "MicroDrop"
    assert browse_model.BrowsePluginsModel(channel_url=LAB).title == "lab"


@pytest.mark.parametrize("status", [401, 403])
def test_added_channel_access_error_propagates_instead_of_cache(monkeypatch, status):
    monkeypatch.setattr(package_installer, "search_channel", _refuse(status))
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    with pytest.raises(ChannelAccessError):
        model.fetch_data()


def _not_found(url, *, env=None):
    raise ChannelNotFoundError(f"No channel found at {url}.")


def test_added_channel_not_found_propagates_instead_of_cache(monkeypatch):
    monkeypatch.setattr(package_installer, "search_channel", _not_found)
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    with pytest.raises(ChannelNotFoundError):
        model.fetch_data()


def test_public_channel_not_found_uses_the_cache(monkeypatch):
    monkeypatch.setattr(package_installer, "search_channel", _not_found)
    monkeypatch.setattr(
        package_installer, "read_cached_index", lambda url=None: [{"name": "a"}]
    )

    assert browse_model.BrowsePluginsModel().fetch_data() == ([{"name": "a"}], True)


def test_show_not_found_says_so_without_a_sign_in():
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)
    model.show_access_error()

    model.show_not_found("No channel found at x.")

    assert model.loaded and model.packages == []
    assert not model.needs_sign_in
    assert model.access_message == "No channel found at x."


def test_public_channel_never_asks_for_a_token(monkeypatch):
    monkeypatch.setattr(package_installer, "search_channel", _refuse(401))
    monkeypatch.setattr(
        package_installer, "read_cached_index", lambda url=None: [{"name": "a"}]
    )

    assert browse_model.BrowsePluginsModel().fetch_data() == ([{"name": "a"}], True)


def test_show_access_error_asks_for_a_token():
    model = browse_model.BrowsePluginsModel(channel_url=SELF_HOSTED, removable=True)
    model.set_packages([{"name": "a", "version": "1.0"}], False)

    model.show_access_error()

    assert model.needs_sign_in and model.packages == []
    assert model.access_message == CHANNEL_SIGN_IN_MESSAGE
    assert not model.browser_sign_in_available


def test_prefix_dev_channel_offers_the_browser_sign_in():
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    model.show_access_error()

    assert model.browser_sign_in_available
    assert model.access_message == CHANNEL_BROWSER_SIGN_IN_MESSAGE


def test_browser_sign_in_lists_the_channel(monkeypatch):
    signed_in = []
    monkeypatch.setattr(
        channel_auth, "sign_in_to_channel_with_browser", signed_in.append
    )
    monkeypatch.setattr(
        package_installer, "search_channel", lambda url: [{"name": "a"}]
    )
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)
    model.show_access_error()

    model.set_packages(*model.do_sign_in_with_browser())

    assert signed_in == [LAB]
    assert not model.needs_sign_in and [p.name for p in model.packages] == ["a"]


def test_browser_sign_in_to_an_account_without_access_says_so(monkeypatch):
    monkeypatch.setattr(
        channel_auth, "sign_in_to_channel_with_browser", lambda url: None
    )
    monkeypatch.setattr(package_installer, "search_channel", _refuse(403))
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    with pytest.raises(ChannelAccessError):
        model.do_sign_in_with_browser()

    model.show_access_error(after_browser_sign_in=True)

    assert model.access_message == CHANNEL_ACCOUNT_REJECTED_MESSAGE


def test_sign_out_of_a_private_channel_asks_for_a_sign_in_again(monkeypatch):
    signed_out = []
    monkeypatch.setattr(channel_auth, "sign_out_of_channel", signed_out.append)
    monkeypatch.setattr(package_installer, "search_channel", _refuse(401))
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    with pytest.raises(ChannelAccessError):
        model.do_sign_out()

    assert signed_out == [LAB]


def test_sign_out_of_a_public_channel_lists_it_again(monkeypatch):
    monkeypatch.setattr(channel_auth, "sign_out_of_channel", lambda url: None)
    monkeypatch.setattr(
        package_installer, "search_channel", lambda url: [{"name": "a"}]
    )
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    assert model.do_sign_out() == ([{"name": "a"}], False)


def test_rejected_token_is_cleared_and_not_saved(monkeypatch):
    signed_in, signed_out = [], []
    monkeypatch.setattr(
        channel_auth,
        "sign_in_to_channel",
        lambda url, token, *, auth_file=None: signed_in.append(
            (url, token, auth_file is not None)
        ),
    )
    monkeypatch.setattr(channel_auth, "sign_out_of_channel", signed_out.append)
    monkeypatch.setattr(package_installer, "search_channel", _refuse(401))
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)
    model.token = " s3cret "

    token = model.take_token()

    assert token == "s3cret" and model.token == ""

    with pytest.raises(ChannelAccessError):
        model.do_sign_in(token)

    assert signed_in == [(LAB, "s3cret", True)] and signed_out == []

    model.show_access_error(after_sign_in=True)

    assert model.access_message == CHANNEL_TOKEN_REJECTED_MESSAGE


def test_sign_in_not_found_and_network_error_do_not_save_token(monkeypatch):
    signed_in = []
    monkeypatch.setattr(
        channel_auth,
        "sign_in_to_channel",
        lambda url, token, *, auth_file=None: signed_in.append(auth_file is None),
    )
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    monkeypatch.setattr(package_installer, "search_channel", _not_found)

    with pytest.raises(ChannelNotFoundError):
        model.do_sign_in("s3cret")

    def offline(url, *, env=None):
        raise InstallError("dns failure")

    monkeypatch.setattr(package_installer, "search_channel", offline)

    with pytest.raises(InstallError) as excinfo:
        model.do_sign_in("s3cret")

    assert not isinstance(excinfo.value, ChannelAccessError)
    assert True not in signed_in


def test_accepted_token_lists_the_channel(monkeypatch):
    signed_in = []
    monkeypatch.setattr(
        channel_auth,
        "sign_in_to_channel",
        lambda url, token, *, auth_file=None: signed_in.append(auth_file is None),
    )
    monkeypatch.setattr(
        package_installer, "search_channel", lambda url, *, env=None: [{"name": "a"}]
    )
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)
    model.show_access_error()

    model.set_packages(*model.do_sign_in("s3cret"))

    assert signed_in == [False, True]
    assert model.loaded and not model.needs_sign_in and model.access_message == ""
    assert [p.name for p in model.packages] == ["a"]


def test_browser_sign_in_that_beats_cancel_returns_reload_marker(monkeypatch):
    handle = CancelHandle()

    def succeed_then_cancel(url, *, cancel=None):
        cancel.cancel()

        return True

    monkeypatch.setattr(
        channel_auth, "sign_in_to_channel_with_browser", succeed_then_cancel
    )
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)
    model.show_access_error()

    assert model.do_sign_in_with_browser(cancel=handle) == (None, False)

    model.mark_for_reload()

    assert not model.loaded
    assert not model.needs_sign_in
    assert model.access_message == ""


def test_browser_sign_in_cancelled_before_success_returns_none(monkeypatch):
    handle = CancelHandle()

    def cancelled(url, *, cancel=None):
        cancel.cancel()

        return False

    monkeypatch.setattr(channel_auth, "sign_in_to_channel_with_browser", cancelled)
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    assert model.do_sign_in_with_browser(cancel=handle) is None


def test_access_error_and_not_found_clear_retained_channel_data(monkeypatch):
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    model = browse_model.BrowsePluginsModel(channel_url=LAB, removable=True)

    model.set_packages([{"name": "secret-plugin", "version": "1.0"}], stale=False)
    model.show_access_error()
    model.drop_installed()
    assert model.packages == []

    model.set_packages([{"name": "secret-plugin", "version": "1.0"}], stale=False)
    model.show_not_found("missing")
    model.drop_installed()
    assert model.packages == []
