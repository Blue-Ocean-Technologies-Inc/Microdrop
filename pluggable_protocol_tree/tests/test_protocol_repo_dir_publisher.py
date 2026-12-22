# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for publishing the protocols folder to app globals."""

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from pluggable_protocol_tree.consts import APP_GLOBALS_KEYS, PROTOCOL_REPO_DIR_KEY
from pluggable_protocol_tree.services import preferences as preferences_module
from pluggable_protocol_tree.services.preferences import (
    ProtocolPreferences,
    ProtocolRepoDirPublisher,
)


class _UnreachableGlobals(dict):
    """App globals whose Redis is down."""

    def __setitem__(self, key, value):
        raise ConnectionError("Redis unreachable")


def _publisher(repo_dir, app_globals):
    preferences = ProtocolPreferences(
        preferences=Preferences(), PROTOCOL_REPO_DIR=str(repo_dir)
    )

    return ProtocolRepoDirPublisher(preferences=preferences, app_globals=app_globals)


def test_key_is_declared_as_owned():
    assert PROTOCOL_REPO_DIR_KEY in APP_GLOBALS_KEYS


def test_publish_writes_the_effective_protocols_folder(tmp_path):
    app_globals = {}

    _publisher(tmp_path, app_globals).publish()

    assert app_globals == {PROTOCOL_REPO_DIR_KEY: str(tmp_path)}


def test_a_changed_protocols_folder_is_published(tmp_path):
    app_globals = {}
    publisher = _publisher(tmp_path, app_globals)
    publisher.publish()
    moved = tmp_path / "moved"

    publisher.preferences.PROTOCOL_REPO_DIR = str(moved)

    assert app_globals[PROTOCOL_REPO_DIR_KEY] == str(moved)


def test_a_folder_saved_through_another_helper_is_published(tmp_path):
    node = Preferences()
    app_globals = {}
    publisher = ProtocolRepoDirPublisher(
        preferences=ProtocolPreferences(preferences=node), app_globals=app_globals
    )
    settings_pane_helper = ProtocolPreferences(preferences=node)

    settings_pane_helper.PROTOCOL_REPO_DIR = str(tmp_path)

    assert publisher.preferences.PROTOCOL_REPO_DIR == str(tmp_path)
    assert app_globals[PROTOCOL_REPO_DIR_KEY] == str(tmp_path)


def test_nothing_is_published_before_publish_is_called(tmp_path):
    app_globals = {}

    _publisher(tmp_path, app_globals)

    assert app_globals == {}


def test_a_joined_frontend_publishes_nothing(tmp_path, monkeypatch):
    app_globals = {}
    monkeypatch.setattr(
        preferences_module, "skip_app_globals_write_when_joined", lambda what: True
    )

    _publisher(tmp_path, app_globals).publish()

    assert app_globals == {}


def test_unreachable_app_globals_is_logged_not_raised(tmp_path):
    _publisher(tmp_path, _UnreachableGlobals()).publish()
