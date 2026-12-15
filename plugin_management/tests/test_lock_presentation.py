# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for lock presentation in manage_model, installed_table,
manage_view, and job_cards."""

# Standard library imports.
import types

# Microdrop package imports.
from plugin_management.group_access import EnabledPreferenceStore
from plugin_management.group_manager import PluginGroup, PluginGroupManager
from plugin_management.installed_table import (
    SourceColumn,
    UpgradeColumn,
    VersionSelectColumn,
)
from plugin_management.job_cards import (
    dispatch_access_notice,
    post_plugins_deferred_card,
    post_plugins_locked_card,
    post_plugins_unlocked_card,
    post_startup_locked_card,
)
from plugin_management.jobs_model import JobCompleted, PluginJobsModel
from plugin_management.manage_controller import ManagePluginsController
from plugin_management.manage_model import (
    GroupRow,
    InstalledPackageRow,
    ManagePluginsModel,
)
from plugin_management.manage_view import GroupCheckboxColumn, GroupLockColumn

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_BLOCK, ICON_LOCK


class _MemoryPrefs:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = str(value)

    def remove(self, key):
        self.data.pop(key, None)

    def flush(self):
        pass


class _LockedGate:
    def distribution_status(self, dist_name):
        if dist_name == "priv-dist":
            return {
                "authorized": False,
                "channel_url": "https://prefix.dev/org/lab",
                "visibility": "private",
                "eligibility": "locked",
                "reason": "Sign in to lab on prefix.dev to use this plugin.",
            }

        return {
            "authorized": True,
            "channel_url": "",
            "visibility": "public",
            "eligibility": "allowed",
            "reason": "",
        }


def test_manage_model_build_rows_shows_saved_choice_and_lock():
    prefs = _MemoryPrefs({"microdrop.plugin_groups.priv_key": "True"})
    store = EnabledPreferenceStore(preferences_provider=lambda: prefs)
    group = PluginGroup(
        name="priv_g",
        label="Private Lab",
        enabled_key="priv_key",
        default_enabled=False,
        dist_name="priv-dist",
        loaded=False,
    )
    manager = PluginGroupManager(
        groups={"priv_g": group},
        access_gate=_LockedGate(),
        preference_store=store,
        dependents_provider=lambda _d, _a: [],
    )
    model = ManagePluginsModel(manager=manager)

    assert len(model.rows) == 1
    row = model.rows[0]
    assert row.enabled is True
    assert row.locked is True
    assert row.lock_tooltip == "Sign in to lab on prefix.dev to use this plugin."
    assert row.channel_url == "https://prefix.dev/org/lab"


def test_locked_group_checkbox_disabled_and_lock_glyph_opens_sign_in():
    row = GroupRow(
        name="priv_g",
        label="Private Lab",
        enabled=True,
        saved_enabled=True,
        locked=True,
        channel_url="https://prefix.dev/org/lab",
        lock_tooltip="Sign in to lab on prefix.dev to use this plugin.",
    )
    checkbox_col = GroupCheckboxColumn(name="enabled")
    lock_col = GroupLockColumn(name="sign_in")
    sign_in_fired = []
    row.on_trait_change(lambda: sign_in_fired.append(True), "sign_in")

    # Checkbox shows the crossed-out glyph and click does not flip saved state.
    checkbox_col.on_click(row)
    assert row.enabled is True
    assert checkbox_col.get_value(row) == ICON_BLOCK
    assert checkbox_col.get_tooltip(row) == (
        "Private Lab is locked. Saved setting is enabled. "
        "Sign in to use it or change this setting."
    )

    row.saved_enabled = False
    assert checkbox_col.get_value(row) == ICON_BLOCK
    assert checkbox_col.get_tooltip(row) == (
        "Private Lab is locked. Saved setting is disabled. "
        "Sign in to change this setting."
    )

    # Lock column shows ICON_LOCK and fires sign_in on click.
    assert lock_col.get_value(row) == ICON_LOCK
    assert lock_col.get_tooltip(row) == (
        "Sign in to lab on prefix.dev to unlock Private Lab."
    )

    row.channel_url = ""
    assert lock_col.get_tooltip(row) == "Sign in to unlock Private Lab."
    lock_col.on_click(row)
    assert sign_in_fired == [True]


def test_locked_installed_row_shows_lock_glyph_and_disables_version_select():
    row = InstalledPackageRow(
        name="priv-dist",
        dist_name="priv-dist",
        version="1.0.0",
        available_versions=["2.0.0", "1.0.0"],
        channel_url="https://prefix.dev/org/lab",
        locked=True,
        lock_tooltip="Sign in to lab on prefix.dev to use this plugin.",
    )
    upgrade_col = UpgradeColumn(name="upgrade")
    version_col = VersionSelectColumn(name="version")
    sign_in_fired = []
    row.on_trait_change(lambda: sign_in_fired.append(True), "sign_in")

    assert version_col.is_editable(row) is False
    assert upgrade_col.get_value(row) == ICON_LOCK
    assert upgrade_col.get_tooltip(row) == (
        "Sign in to lab on prefix.dev to unlock priv-dist."
    )
    assert SourceColumn(name="source_label").get_value(row) == "lab"
    upgrade_col.on_click(row)
    assert sign_in_fired == [True]


class _PendingGate:
    def distribution_status(self, _dist_name):
        return {
            "authorized": False,
            "channel_url": "https://prefix.dev/org/lab",
            "visibility": "unknown",
            "eligibility": "pending",
            "reason": "Checking access…",
        }


def test_rows_waiting_for_an_access_check_say_checking_access():
    store = EnabledPreferenceStore(preferences_provider=lambda: _MemoryPrefs())
    group = PluginGroup(name="priv_g", label="Private Lab", dist_name="priv-dist")
    manager = PluginGroupManager(
        groups={"priv_g": group},
        access_gate=_PendingGate(),
        preference_store=store,
        dependents_provider=lambda _d, _a: [],
    )
    model = ManagePluginsModel(manager=manager)
    model.installed_rows = [
        InstalledPackageRow(
            name="priv-dist",
            dist_name="priv-dist",
            channel_url="https://prefix.dev/org/lab",
        )
    ]
    model.refresh_lock_states()
    group_row = model.rows[0]
    installed_row = model.installed_rows[0]
    checking = "Checking access to lab…"
    retry = f"{checking} Click to retry."

    assert GroupLockColumn(name="sign_in").get_tooltip(group_row) == retry
    assert GroupCheckboxColumn(name="enabled").get_tooltip(group_row) == (
        "Private Lab: checking access. Saved setting is disabled."
    )
    assert UpgradeColumn(name="upgrade").get_tooltip(installed_row) == retry

    # A channel classified private and locked asks for a sign-in again.
    manager.access_gate = _LockedGate()
    model.refresh_lock_states()

    assert GroupLockColumn(name="sign_in").get_tooltip(group_row) == (
        "Sign in to lab on prefix.dev to unlock Private Lab."
    )


def test_access_notification_cards_wording():
    posted = []
    post_plugins_locked_card(3, "prefix.dev", post_notification=posted.append)
    post_plugins_deferred_card(post_notification=posted.append)
    post_plugins_unlocked_card(3, 2, post_notification=posted.append)
    post_startup_locked_card(2, post_notification=posted.append)
    dispatch_access_notice("deferred", {}, post_notification=posted.append)

    assert posted[0]["title"] == "3 plugins locked · Signed out of prefix.dev."
    assert (
        posted[1]["title"] == "Access locked. Plugins will stop when the protocol ends."
    )
    assert posted[2]["title"] == "3 plugins unlocked · 2 enabled."
    assert posted[3]["title"] == "2 plugins locked · Sign in to use."
    assert posted[4]["title"] == posted[1]["title"]


def test_access_job_completion_drops_the_edit_of_a_group_that_locked():
    prefs = _MemoryPrefs({"microdrop.plugin_groups.priv_key": "True"})
    store = EnabledPreferenceStore(preferences_provider=lambda: prefs)

    class _ToggleableGate:
        def __init__(self):
            self.locked = False

        def distribution_status(self, dist_name):
            if dist_name == "priv-dist" and self.locked:
                return {
                    "authorized": False,
                    "channel_url": "https://prefix.dev/org/lab",
                    "visibility": "private",
                    "eligibility": "locked",
                    "reason": "Sign in to lab on prefix.dev.",
                }

            return {
                "authorized": True,
                "channel_url": "",
                "visibility": "public",
                "eligibility": "allowed",
                "reason": "",
            }

    gate = _ToggleableGate()
    group = PluginGroup(
        name="priv_g",
        label="Private Lab",
        enabled_key="priv_key",
        default_enabled=True,
        dist_name="priv-dist",
        loaded=True,
    )
    manager = PluginGroupManager(
        groups={"priv_g": group},
        access_gate=gate,
        preference_store=store,
        dependents_provider=lambda _d, _a: [],
    )
    jobs = PluginJobsModel(dispatch=lambda fn, *a: fn(*a))
    model = ManagePluginsModel(manager=manager, jobs=jobs)
    controller = ManagePluginsController(model=model, auto_load_installed=False)

    # User unchecks the row without clicking Apply yet.
    original_row = model.rows[0]
    original_row.enabled = False

    # Access-only job completes after channel locks: updates lock state in-place,
    # preserving the row identity, and reports and keeps the saved choice.
    gate.locked = True
    jobs.completed = JobCompleted(
        label="Updating plugin access…", succeeded=True, kind="access"
    )

    assert controller.model.rows[0] is original_row
    assert original_row.locked is True
    assert original_row.enabled is True
    assert GroupCheckboxColumn(name="enabled").get_tooltip(original_row) == (
        "Private Lab is locked. Saved setting is enabled. "
        "Sign in to use it or change this setting."
    )

    # After unlock, Apply leaves the saved choice as it was.
    gate.locked = False
    jobs.completed = JobCompleted(
        label="Updating plugin access…", succeeded=True, kind="access"
    )

    assert model.desired() == {"priv_g": True}


def test_locked_checkbox_tooltip_reports_the_saved_choice():
    row = GroupRow(
        name="priv_g",
        label="Private Lab",
        enabled=False,
        saved_enabled=True,
        locked=True,
    )

    assert GroupCheckboxColumn(name="enabled").get_tooltip(row) == (
        "Private Lab is locked. Saved setting is enabled. "
        "Sign in to use it or change this setting."
    )


def test_lock_glyph_signs_in_only_for_sign_in_locks():
    reasons = {
        "dependency": "Requires locked plugin 'priv-dist'.",
        "not_found": "Channel not found (HTTP 404).",
        "unverified": "Channel visibility could not be verified.",
        "unknown_source": "Source channel could not be determined.",
    }

    for kind, reason in reasons.items():
        decision = {
            "authorized": False,
            "channel_url": "https://prefix.dev/org/lab",
            "visibility": "private",
            "eligibility": "locked",
            "reason": reason,
            "lock_kind": kind,
        }
        gate = types.SimpleNamespace(distribution_status=lambda _d, d=decision: d)
        store = EnabledPreferenceStore(preferences_provider=lambda: _MemoryPrefs())
        manager = PluginGroupManager(
            groups={"priv_g": PluginGroup(name="priv_g", dist_name="priv-dist")},
            access_gate=gate,
            preference_store=store,
            dependents_provider=lambda _d, _a: [],
        )
        model = ManagePluginsModel(manager=manager)
        model.installed_rows = [
            InstalledPackageRow(
                name="priv-dist",
                dist_name="priv-dist",
                channel_url="https://prefix.dev/org/lab",
            )
        ]
        model.refresh_lock_states()
        group_row = model.rows[0]
        installed_row = model.installed_rows[0]
        sign_in_fired = []
        group_row.on_trait_change(lambda: sign_in_fired.append(True), "sign_in")
        installed_row.on_trait_change(lambda: sign_in_fired.append(True), "sign_in")

        expected = f"{reason} Click to retry." if kind == "unverified" else reason

        assert GroupLockColumn(name="sign_in").get_tooltip(group_row) == expected
        assert UpgradeColumn(name="upgrade").get_tooltip(installed_row) == expected

        GroupLockColumn(name="sign_in").on_click(group_row)
        UpgradeColumn(name="upgrade").on_click(installed_row)

        assert sign_in_fired == []


def test_locked_checkbox_tooltip_follows_the_lock_kind():
    reason = "Channel not found (HTTP 404)."
    cases = {
        "sign_in": (
            "Private Lab is locked. Saved setting is {state}. {tail}",
            {
                True: "Sign in to use it or change this setting.",
                False: "Sign in to change this setting.",
            },
        ),
        "pending": (
            "Private Lab: checking access. Saved setting is {state}.{tail}",
            {},
        ),
        "not_found": ("Private Lab is locked. Saved setting is {state}. {tail}", {}),
    }

    for kind, (template, tails) in cases.items():
        for saved in (True, False):
            row = GroupRow(
                name="priv_g",
                label="Private Lab",
                saved_enabled=saved,
                locked=True,
                lock_kind=kind,
                lock_tooltip=reason,
            )
            state = "enabled" if saved else "disabled"
            tail = tails.get(saved, reason if kind == "not_found" else "")

            assert GroupCheckboxColumn(name="enabled").get_tooltip(row) == (
                template.format(state=state, tail=tail)
            )
