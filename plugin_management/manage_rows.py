# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Row models of the Manage Plugins dialog and the installed-plugin
details pane."""

# Standard library imports.
import html

# Enthought library imports.
from traits.api import Bool, Enum, Event, HasTraits, List, Str, observe

# Microdrop utils imports.
from microdrop_utils.plugin_access_decisions import LOCK_KINDS

# Local imports.
from . import channels, package_installer
from .access_model import lock_tooltip_for_channel
from .browse_model import _DETAILS_CSS, _version_key
from .consts import (
    DEFAULT_CHANNEL_TAB_LABEL,
    INSTALLED_STATE_CURRENT,
    INSTALLED_STATE_OFFLINE,
    INSTALLED_STATE_SIGN_IN_REQUIRED,
    INSTALLED_STATE_UNKNOWN_SOURCE,
    INSTALLED_STATE_UPGRADE_AVAILABLE,
    PLUGIN_CHANNEL_URL,
)


def _available_versions(dist_name, channel, current=""):
    """Versions of ``dist_name`` present in the cached ``channel`` package list,
    newest first. Always includes the currently-installed ``current`` version
    so the dropdown can preselect it even when the channel cache is stale or
    missing that build."""
    target = package_installer.normalize_package_name(dist_name)
    versions = {
        str(pkg.get("version", ""))
        for pkg in channel
        if pkg.get("name")
        and package_installer.normalize_package_name(pkg["name"]) == target
        and pkg.get("version")
    }

    if current:
        versions.add(current)

    return sorted((v for v in versions if v), key=_version_key, reverse=True)


def source_display_name(channel_url):
    """Short human-readable source name for ``channel_url``."""
    if not channel_url:
        return "Unknown source"

    normalized = channels.normalize_channel_url(channel_url)

    if normalized == channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
        return DEFAULT_CHANNEL_TAB_LABEL

    return channels.channel_name(normalized) or normalized


#: Human-readable status text per installed-package check state.
_INSTALLED_STATE_LABELS = {
    INSTALLED_STATE_CURRENT: "Up to date",
    INSTALLED_STATE_UPGRADE_AVAILABLE: "Update available",
    INSTALLED_STATE_SIGN_IN_REQUIRED: "Sign-in required to check for updates",
    INSTALLED_STATE_OFFLINE: "Offline — could not check for updates",
    INSTALLED_STATE_UNKNOWN_SOURCE: "Source channel unknown — not checked",
}

_UNCHECKED_STATES = frozenset(
    {
        INSTALLED_STATE_SIGN_IN_REQUIRED,
        INSTALLED_STATE_OFFLINE,
        INSTALLED_STATE_UNKNOWN_SOURCE,
    }
)


class GroupRow(HasTraits):
    """One toggleable plugin group as shown in the dialog."""

    name = Str()
    label = Str()

    #: Checkbox state, including an edit not yet applied.
    enabled = Bool(False)

    #: The group's persisted choice, which a locked row reports.
    saved_enabled = Bool(False)

    locked = Bool(False)

    #: Why the row is locked; only sign-in kinds offer the Sign in action.
    lock_kind = Enum(LOCK_KINDS)

    lock_tooltip = Str()
    channel_url = Str()
    sign_in = Event()

    #: Fired by the lock glyph of a row whose channel access is checked again.
    retry_access = Event()


class InstalledPackageRow(HasTraits):
    """One installed plugin *package* in the Installed Packages table.

    ``version`` is the current/selected version — the controller observes it
    and installs the chosen build. The three Events are fired by the table's
    glyph columns; the controller observes them to open docs / upgrade /
    uninstall. Qt-free."""

    name = Str()  # package (distribution) name, shown in the table
    dist_name = Str()  # join key for versions + docs (== name here)
    label = Str()  # friendly manifest label, used in dialogs
    manifest_name = Str()
    group_names = List(Str)

    version = Str()  # current / selected version
    available_versions = List(Str)  # dropdown choices, newest first
    channel_url = Str(PLUGIN_CHANNEL_URL)  # channel the package came from
    doc_url = Str()  # repo/docs URL, "" until the plugin re-releases

    #: Short channel name shown in the Source column.
    source_label = Str()

    #: Per-row update-check state (current, upgrade_available, sign_in_required,
    #: offline, unknown_source).
    check_state = Str(INSTALLED_STATE_CURRENT)

    #: True while a plugin job is active; gates per-row mutations.
    busy = Bool(False)

    #: True when the package's private source channel is currently locked.
    locked = Bool(False)

    #: Why the row is locked; only sign-in kinds offer the Sign in action.
    lock_kind = Enum(LOCK_KINDS)

    #: Tooltip explaining why the package is locked and which channel to sign in to.
    lock_tooltip = Str()

    open_docs = Event()
    upgrade = Event()
    uninstall = Event()
    sign_in = Event()

    #: Fired by the lock glyph of a row whose channel access is checked again.
    retry_access = Event()

    def traits_init(self):
        if not self.source_label:
            self.source_label = source_display_name(self.channel_url)

    @observe("channel_url")
    def _sync_source_label(self, event):
        self.source_label = source_display_name(event.new)

    def upgrade_available(self):
        """True when the channel offers a newer version than the installed
        one. ``available_versions`` is newest-first and always contains the
        current version, so a differing head is exactly 'newer exists'. Never
        reports an upgrade when the channel could not be checked."""
        if self.check_state in _UNCHECKED_STATES:
            return False

        return (
            bool(self.available_versions) and self.available_versions[0] != self.version
        )


def format_installed_details_html(row, stylesheet=""):
    """Styled HTML details for an installed package (shown in the details pane).
    The documentation URL is a real ``<a href>`` the HTMLEditor opens in the
    system browser; every value is HTML-escaped. Reuses the browse panel's CSS
    so both details views look the same in light/dark."""

    def esc(value):
        return html.escape(str(value if value is not None else ""))

    doc = (
        f'<a href="{esc(row.doc_url)}">{esc(row.doc_url)}</a>'
        if row.doc_url
        else "<i>Available after the plugin's next release.</i>"
    )
    versions = ", ".join(esc(v) for v in row.available_versions) or esc(row.version)
    groups = ", ".join(esc(g) for g in row.group_names) or "—"
    source_text = esc(row.source_label or source_display_name(row.channel_url))

    if row.channel_url:
        source_text = (
            f"{source_text} <span class='meta'>({esc(row.channel_url)})</span>"
        )

    status_text = _INSTALLED_STATE_LABELS.get(row.check_state, "")

    if row.locked:
        status_text = row.lock_tooltip or lock_tooltip_for_channel(
            row.channel_url, kind=row.lock_kind
        )
    elif row.upgrade_available():
        status_text = f"Update available ({row.available_versions[0]})"

    detail_rows = [
        ("Package", esc(row.dist_name)),
        ("Source", source_text),
        ("Installed version", esc(row.version)),
        ("Status", esc(status_text)),
        ("Available versions", versions),
        ("Documentation", doc),
        ("Plugin groups", groups),
    ]
    row_html = "".join(
        f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in detail_rows
    )
    css_text = stylesheet or _DETAILS_CSS

    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{css_text}</style></head><body>"
        f"<h2>{esc(row.label or row.dist_name)}</h2><table>{row_html}</table>"
        f"</body></html>"
    )
