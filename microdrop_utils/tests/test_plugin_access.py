# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure unit tests for ActivationGate, cold start, foreign snapshots, and
IsolatingPluginManager final guard."""

# Standard library imports.
import json
from datetime import datetime, timedelta, timezone

# Enthought library imports.
from envisage.api import Application, Plugin

# Microdrop utils imports.
from microdrop_utils.deferred_plugins import DeferredPlugin
from microdrop_utils.isolating_plugin_manager import IsolatingPluginManager
from microdrop_utils.json_state_file import write_json_state
from microdrop_utils.plugin_access import ActivationGate
from microdrop_utils.plugin_sources import (
    installed_package_channels,
    installed_package_dependencies,
)

PRIVATE_CHANNEL = "https://prefix.dev/org/lab"
PUBLIC_CHANNEL = "https://prefix.dev/microdrop-plugins"


class _FakeClock:
    def __init__(self, start=None):
        self.now = start or datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now = self.now + timedelta(**kwargs)


def _make_gate(tmp_path, clock, *, channels_map=None, ownership=None):
    if channels_map is None:
        channels_map = {"priv-plugin": PRIVATE_CHANNEL, "pub-plugin": PUBLIC_CHANNEL}

    return ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=clock,
        package_channels_provider=lambda _names=None: channels_map,
        package_dependencies_provider=lambda _names=None: {
            name: set() for name in channels_map
        },
        ownership_provider=lambda: (
            ownership
            if ownership is not None
            else (
                {"priv_pkg.plugin:PrivatePlugin": "priv-plugin"},
                {"priv_pkg": "priv-plugin"},
                {"priv-plugin"},
            )
        ),
    )


def test_cold_start_locks_external_and_allows_builtin(tmp_path):
    clock = _FakeClock()
    gate = _make_gate(
        tmp_path,
        clock,
        channels_map={
            "priv-plugin": PRIVATE_CHANNEL,
            "pub-plugin": PUBLIC_CHANNEL,
            "corrupt-conda-plugin": "",
        },
    )

    assert gate.is_distribution_authorized("") is True
    assert gate.is_distribution_authorized("microdrop-py") is True
    assert gate.is_distribution_authorized("priv-plugin") is False
    # Non-conda distributions (e.g. editable pip -e clones) are exempt.
    assert gate.is_distribution_authorized("editable-local-plugin") is True
    # Conda package whose record exists with an unreadable channel stays locked.
    assert gate.is_distribution_authorized("corrupt-conda-plugin") is False


def test_unreadable_conda_meta_fails_closed(tmp_path):
    clock = _FakeClock()
    gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=clock,
        package_channels_provider=lambda _names=None: None,
        ownership_provider=lambda: ({}, {}, {"priv-plugin"}),
    )

    assert gate.is_distribution_authorized("") is True
    assert gate.is_distribution_authorized("priv-plugin") is False


def test_first_run_seeds_builtin_public_channel_and_unclassified_is_pending(tmp_path):
    clock = _FakeClock()
    gate = _make_gate(tmp_path, clock)

    # Built-in public channel is allowed on first run with no plugin_access.json.
    pub = gate.distribution_status("pub-plugin")
    assert pub["authorized"] is True
    assert pub["visibility"] == "public"
    assert pub["eligibility"] == "allowed"

    # Unclassified non-default channel reports pending "Checking access…".
    priv = gate.distribution_status("priv-plugin")
    assert priv["authorized"] is False
    assert priv["eligibility"] == "pending"
    assert priv["reason"] == "Checking access…"

    # A later 401/403 snapshot reclassifies the built-in channel as private/locked.
    reclassified = {
        "environment_id": "env-local",
        "origin": "listener.local",
        "revision": 1,
        "checked_at": "2026-12-15T12:00:00Z",
        "channels": {
            PUBLIC_CHANNEL: {
                "channel_url": PUBLIC_CHANNEL,
                "visibility": "private",
                "eligibility": "locked",
                "reason": "Sign in to microdrop-plugins on prefix.dev.",
                "generation": 0,
            }
        },
    }
    assert gate.apply_snapshot(reclassified) is True
    assert gate.is_distribution_authorized("pub-plugin") is False


def test_startup_gate_blocks_dependents_of_locked_plugin_and_fails_closed(tmp_path):
    clock = _FakeClock()
    gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=clock,
        package_channels_provider=lambda _names=None: {
            "priv-plugin": PRIVATE_CHANNEL,
            "pub-plugin": PUBLIC_CHANNEL,
        },
        package_dependencies_provider=lambda _names=None: {
            "pub-plugin": {"priv-plugin"},
            "priv-plugin": set(),
        },
        ownership_provider=lambda: (
            {
                "priv_pkg.plugin:PrivatePlugin": "priv-plugin",
                "pub_pkg.plugin:PublicPlugin": "pub-plugin",
            },
            {"priv_pkg": "priv-plugin", "pub_pkg": "pub-plugin"},
            {"priv-plugin", "pub-plugin"},
        ),
    )

    pub_deferred = DeferredPlugin(spec="pub_pkg.plugin:PublicPlugin")
    builtin_deferred = DeferredPlugin(spec="builtin_pkg.plugin:BuiltinPlugin")

    assert gate.is_distribution_authorized("pub-plugin") is False
    assert "priv-plugin" in gate.distribution_status("pub-plugin")["reason"]
    assert gate.is_spec_authorized("pub_pkg.plugin:PublicPlugin") is False
    assert gate.filter_startup_plugins([pub_deferred, builtin_deferred]) == [
        builtin_deferred
    ]

    # When dependency metadata cannot be read, external conda plugins fail closed.
    broken_deps_gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=clock,
        package_channels_provider=lambda _names=None: {"pub-plugin": PUBLIC_CHANNEL},
        package_dependencies_provider=lambda _names=None: None,
        ownership_provider=lambda: ({}, {}, {"pub-plugin"}),
    )

    assert broken_deps_gate.is_distribution_authorized("pub-plugin") is False


def test_gate_honours_persisted_signed_out_host_marker(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "plugin_access.json"
    valid_until = (clock() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json_state(
        state_file,
        {
            "environments": {
                "env-local": {
                    "revision": 2,
                    "host_generations": {"prefix.dev": 1},
                    "signed_out_hosts": ["prefix.dev"],
                    "channels": {
                        PRIVATE_CHANNEL: {
                            "channel_url": PRIVATE_CHANNEL,
                            "visibility": "private",
                            "eligibility": "allowed",
                            "generation": 1,
                            "valid_until_utc": valid_until,
                        }
                    },
                }
            }
        },
    )

    gate = _make_gate(tmp_path, clock)
    assert gate.is_distribution_authorized("priv-plugin") is False


def test_gate_locks_on_clock_rollback_beyond_skew_allowance(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "plugin_access.json"
    validated = clock().strftime("%Y-%m-%dT%H:%M:%SZ")
    valid_until = (clock() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json_state(
        state_file,
        {
            "environments": {
                "env-local": {
                    "revision": 1,
                    "host_generations": {"prefix.dev": 1},
                    "channels": {
                        PRIVATE_CHANNEL: {
                            "channel_url": PRIVATE_CHANNEL,
                            "visibility": "private",
                            "eligibility": "allowed",
                            "generation": 1,
                            "last_validated_utc": validated,
                            "valid_until_utc": valid_until,
                        }
                    },
                }
            }
        },
    )

    gate = _make_gate(tmp_path, clock)

    # Small skew (4 minutes back) is tolerated.
    clock.advance(minutes=-4)
    assert gate.is_distribution_authorized("priv-plugin") is True

    # Rollback beyond 5 minutes locks immediately.
    clock.advance(minutes=-2)
    assert gate.is_distribution_authorized("priv-plugin") is False


def test_foreign_snapshot_and_older_revision_rejected(tmp_path):
    clock = _FakeClock()
    gate = _make_gate(tmp_path, clock)
    valid_until = (clock() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")

    foreign = {
        "environment_id": "env-other",
        "origin": "listener.other",
        "revision": 10,
        "checked_at": "2026-12-15T12:00:00Z",
        "channels": {
            PRIVATE_CHANNEL: {
                "channel_url": PRIVATE_CHANNEL,
                "visibility": "private",
                "eligibility": "allowed",
                "generation": 1,
                "valid_until_utc": valid_until,
            }
        },
    }

    assert gate.apply_snapshot(foreign) is False
    assert gate.is_distribution_authorized("priv-plugin") is False

    local = dict(foreign, environment_id="env-local", revision=2)

    assert gate.apply_snapshot(local) is True
    assert gate.is_distribution_authorized("priv-plugin") is True

    # Older revision is ignored.
    stale = dict(local, revision=1, channels={})

    assert gate.apply_snapshot(stale) is False
    assert gate.is_distribution_authorized("priv-plugin") is True


def test_grace_expiry_enforced_synchronously(tmp_path):
    clock = _FakeClock()
    state_file = tmp_path / "plugin_access.json"
    valid_until = (clock() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json_state(
        state_file,
        {
            "environments": {
                "env-local": {
                    "revision": 1,
                    "host_generations": {"prefix.dev": 1},
                    "channels": {
                        PRIVATE_CHANNEL: {
                            "channel_url": PRIVATE_CHANNEL,
                            "visibility": "private",
                            "eligibility": "allowed",
                            "generation": 1,
                            "valid_until_utc": valid_until,
                        }
                    },
                }
            }
        },
    )

    gate = _make_gate(tmp_path, clock)

    assert gate.is_distribution_authorized("priv-plugin") is True

    clock.advance(days=8)

    assert gate.is_distribution_authorized("priv-plugin") is False


def test_filter_startup_plugins_blocks_locked_deferred_without_importing(tmp_path):
    clock = _FakeClock()
    gate = _make_gate(tmp_path, clock)
    locked_deferred = DeferredPlugin(spec="priv_pkg.plugin:PrivatePlugin")
    builtin_deferred = DeferredPlugin(spec="builtin_pkg.plugin:BuiltinPlugin")

    filtered = gate.filter_startup_plugins([locked_deferred, builtin_deferred])

    assert filtered == [builtin_deferred]


def test_isolating_plugin_manager_withdraws_denied_plugin_without_failure(tmp_path):
    clock = _FakeClock()

    class _LockedPlugin(Plugin):
        id = "locked.plugin"
        name = "Locked Plugin"
        started = False

        def start(self):
            self.started = True

    gate = _make_gate(
        tmp_path,
        clock,
        ownership=(
            {f"{_LockedPlugin.__module__}:{_LockedPlugin.__name__}": "priv-plugin"},
            {},
            {"priv-plugin"},
        ),
    )

    plugin = _LockedPlugin()
    manager = IsolatingPluginManager(access_gate=gate)
    app = Application(plugins=[plugin], plugin_manager=manager)

    started = manager.start_isolated(plugin)

    assert started is False
    assert plugin.started is False
    assert app.get_plugin("locked.plugin") is None
    assert manager.load_status.get_record("locked.plugin") is None


def test_bad_conda_record_locks_only_its_own_plugin(tmp_path):
    meta_dir = tmp_path / "conda-meta"
    meta_dir.mkdir()
    (meta_dir / "pub-plugin-1.0-py_0.json").write_text(
        json.dumps({"name": "pub-plugin", "channel": PUBLIC_CHANNEL, "depends": []}),
        encoding="utf-8",
    )
    (meta_dir / "odd-plugin-1.0-py_0.json").write_text(
        json.dumps({"name": "odd-plugin", "channel": PUBLIC_CHANNEL, "depends": 1}),
        encoding="utf-8",
    )
    (meta_dir / "bad-plugin-1.0-py_0.json").write_text("{not json", encoding="utf-8")
    gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=_FakeClock(),
        package_channels_provider=lambda names: installed_package_channels(
            tmp_path, strict=True, include_unknown=True, package_names=names
        ),
        package_dependencies_provider=lambda names: installed_package_dependencies(
            tmp_path, strict=True, package_names=names
        ),
        ownership_provider=lambda: (
            {},
            {},
            {"pub-plugin", "odd-plugin", "bad-plugin", "editable-plugin"},
        ),
    )

    bad = gate.distribution_status("bad-plugin")
    odd = gate.distribution_status("odd-plugin")

    assert bad["reason"] == "Source channel could not be determined."
    assert odd["reason"] == "Plugin dependency information could not be read."
    assert gate.is_distribution_authorized("pub-plugin") is True
    assert gate.is_distribution_authorized("editable-plugin") is True


def test_unconfirmed_sign_in_locks_at_startup_but_not_live(tmp_path):
    clock = _FakeClock()
    record = {
        "channel_url": PRIVATE_CHANNEL,
        "visibility": "private",
        "eligibility": "grace",
        "generation": 1,
        "last_validated_utc": clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "valid_until_utc": (clock() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "revalidation_pending": True,
    }
    write_json_state(
        tmp_path / "plugin_access.json",
        {
            "environments": {
                "env-local": {
                    "revision": 1,
                    "host_generations": {"prefix.dev": 1},
                    "channels": {PRIVATE_CHANNEL: record},
                }
            }
        },
    )

    gate = _make_gate(tmp_path, clock)

    assert gate.is_distribution_authorized("priv-plugin") is False

    snapshot = {
        "environment_id": "env-local",
        "revision": 1,
        "channels": {PRIVATE_CHANNEL: record},
    }

    assert gate.apply_snapshot(snapshot) is True
    assert gate.is_distribution_authorized("priv-plugin") is True


def test_editable_clone_requiring_a_locked_plugin_is_locked(tmp_path):
    requirements = {"editable-plugin": {"priv-plugin", "numpy"}, "solo-plugin": set()}
    gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=_FakeClock(),
        package_channels_provider=lambda _names=None: {"priv-plugin": PRIVATE_CHANNEL},
        package_dependencies_provider=lambda _names=None: {"priv-plugin": set()},
        ownership_provider=lambda: (
            {},
            {"editable_pkg": "editable-plugin"},
            {"priv-plugin", "editable-plugin", "solo-plugin"},
        ),
        python_requirements_provider=lambda name: requirements.get(name, set()),
    )

    editable = gate.distribution_status("editable-plugin")

    assert editable["authorized"] is False
    assert editable["reason"] == "Requires locked plugin 'priv-plugin'."
    assert gate.is_spec_authorized("editable_pkg.plugin:EditablePlugin") is False
    assert gate.is_distribution_authorized("solo-plugin") is True


def test_requirements_are_read_once_per_provenance_refresh(tmp_path):
    reads = []

    def requirements(name):
        reads.append(name)

        return set()

    gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=_FakeClock(),
        package_channels_provider=lambda _names=None: {},
        package_dependencies_provider=lambda _names=None: {},
        ownership_provider=lambda: ({}, {}, {"editable-plugin"}),
        python_requirements_provider=requirements,
    )

    for _row in range(3):
        gate.distribution_status("editable-plugin")

    assert reads == ["editable-plugin"]

    gate.refresh_provenance()
    gate.distribution_status("editable-plugin")

    assert reads == ["editable-plugin", "editable-plugin"]


def test_locked_decisions_carry_the_kind_of_their_lock(tmp_path):
    gate = _make_gate(
        tmp_path,
        _FakeClock(),
        channels_map={"priv-plugin": PRIVATE_CHANNEL, "lost-plugin": ""},
    )

    assert gate.distribution_status("priv-plugin")["lock_kind"] == "pending"
    assert gate.distribution_status("lost-plugin")["lock_kind"] == "unknown_source"

    def snapshot(revision, **status):
        return {
            "environment_id": "env-local",
            "origin": "listener.local",
            "revision": revision,
            "checked_at": "2026-12-15T12:00:00Z",
            "channels": {PRIVATE_CHANNEL: {"channel_url": PRIVATE_CHANNEL, **status}},
        }

    gate.apply_snapshot(
        snapshot(
            1,
            visibility="private",
            eligibility="locked",
            reason="Channel not found (HTTP 404).",
            lock_kind="not_found",
        )
    )

    assert gate.distribution_status("priv-plugin")["lock_kind"] == "not_found"

    gate.apply_snapshot(snapshot(2, visibility="private", eligibility="locked"))

    assert gate.distribution_status("priv-plugin")["lock_kind"] == "sign_in"

    gate.apply_snapshot(snapshot(3, visibility="unknown", eligibility="locked"))

    assert gate.distribution_status("priv-plugin")["lock_kind"] == "unverified"


def test_unreadable_requirements_are_read_again(tmp_path):
    answers = [None, {"priv-plugin"}]
    gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=_FakeClock(),
        package_channels_provider=lambda _names=None: {"priv-plugin": PRIVATE_CHANNEL},
        package_dependencies_provider=lambda _names=None: {"priv-plugin": set()},
        ownership_provider=lambda: ({}, {}, {"priv-plugin", "editable-plugin"}),
        python_requirements_provider=lambda _name: answers.pop(0),
    )

    unreadable = gate.distribution_status("editable-plugin")
    readable = gate.distribution_status("editable-plugin")

    assert unreadable["reason"] == "Plugin dependency information could not be read."
    assert readable["reason"] == "Requires locked plugin 'priv-plugin'."


def test_older_snapshot_of_the_same_revision_is_ignored(tmp_path):
    gate = _make_gate(tmp_path, _FakeClock())

    def snapshot(checked_at, eligibility):
        return {
            "environment_id": "env-local",
            "origin": "listener.local",
            "revision": 4,
            "checked_at": checked_at,
            "channels": {
                PRIVATE_CHANNEL: {
                    "channel_url": PRIVATE_CHANNEL,
                    "visibility": "private",
                    "eligibility": eligibility,
                    "last_validated_utc": "2026-12-15T12:00:00Z",
                    "valid_until_utc": "2026-12-22T12:00:00Z",
                }
            },
        }

    assert gate.apply_snapshot(snapshot("2026-12-15T12:30:00Z", "allowed")) is True
    assert gate.apply_snapshot(snapshot("2026-12-15T12:10:00Z", "locked")) is False
    assert gate.is_distribution_authorized("priv-plugin") is True
    assert gate.apply_snapshot(snapshot("2026-12-15T12:30:00Z", "locked")) is True
