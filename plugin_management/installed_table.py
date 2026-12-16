# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TableEditor + columns for the Installed Packages tab (issue #532).

Real-grid rendering (like the alpha view table): Name / Version as text, and
Documentation / Upgrade / Uninstall as Material-glyph action columns. The
reusable column types live in ``microdrop_utils.traitsui_qt_helpers``
(``GlyphActionColumn`` for the click-to-fire glyphs, ``EnumSelectColumn`` for
the version dropdown that blanks its static text while editing); only the
docs- and upgrade-specific enabled/disabled treatments are defined locally.
"""

# Enthought library imports.
from traitsui.api import TableEditor

# Microdrop style imports.
from microdrop_style.icons.icons import (
    ICON_CHECK,
    ICON_DELETE,
    ICON_DESCRIPTION,
    ICON_LOCK,
    ICON_SYNC_PROBLEM,
    ICON_UPGRADE,
    ICON_WARNING,
)

# Microdrop utils imports.
from microdrop_utils.plugin_access_decisions import (
    LOCK_SIGN_IN,
    RETRYABLE_LOCK_KINDS,
)
from microdrop_utils.traitsui_qt_helpers import (
    EnumSelectColumn,
    GlyphActionColumn,
    ObjectColumn,
)

# Local imports.
from .access_model import (
    lock_tooltip_for_channel,
    unlock_tooltip_for_channel,
)
from .consts import (
    INSTALLED_STATE_OFFLINE,
    INSTALLED_STATE_SIGN_IN_REQUIRED,
    INSTALLED_STATE_UNKNOWN_SOURCE,
)
from .dialog_styles import (
    DESKTOP_GLYPH_PX,
    glyph_font,
    muted_cell_color,
    readable_severity_color,
)

_BUSY_TOOLTIP = "Wait for the current plugin change to finish."


def sign_in_action_tooltip(object):
    """Tooltip and accessible name of a locked row's lock glyph: the Sign in
    action when signing in unlocks the row, otherwise the row's lock reason."""
    channel_url = getattr(object, "channel_url", "")
    kind = getattr(object, "lock_kind", LOCK_SIGN_IN)

    if kind != LOCK_SIGN_IN:
        return getattr(object, "lock_tooltip", "") or lock_tooltip_for_channel(
            channel_url, kind=kind
        )

    name = getattr(object, "label", "") or getattr(object, "name", "plugin")

    return unlock_tooltip_for_channel(channel_url, name)


def click_lock(object):
    """Run a locked row's lock-glyph action: Sign in for sign-in locks, check
    access again for a channel not yet or not verifiably checked."""
    kind = getattr(object, "lock_kind", LOCK_SIGN_IN)

    if kind == LOCK_SIGN_IN:
        object.sign_in = True
    elif kind in RETRYABLE_LOCK_KINDS:
        object.retry_access = True


class LockedRowTextColumn(ObjectColumn):
    """Text column whose cells are muted while the row's channel is locked;
    selected rows keep the palette's highlighted-text contrast."""

    def get_text_color(self, object):
        if getattr(object, "locked", False):
            return muted_cell_color()

        return super().get_text_color(object)


class SourceColumn(LockedRowTextColumn):
    """Provenance column showing the short channel name and full URL tooltip."""

    def get_value(self, object):
        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return "Unknown source"

        return getattr(object, "source_label", "") or "Unknown source"

    def get_tooltip(self, object):
        url = getattr(object, "channel_url", "")
        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return (
                f"{url}\nSign in required to check for updates."
                if url
                else ("Sign in required to check for updates.")
            )

        if state == INSTALLED_STATE_OFFLINE:
            return (
                f"{url}\nOffline — could not check for updates."
                if url
                else ("Offline — could not check for updates.")
            )

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return "Could not determine which channel this plugin came from."

        return url


class _PluginGlyphColumn(GlyphActionColumn):
    """GlyphActionColumn using the unified plugin-dialog desktop glyph size."""

    def traits_init(self):
        super().traits_init()
        self.text_font = glyph_font(DESKTOP_GLYPH_PX)


class DocColumn(_PluginGlyphColumn):
    """Documentation glyph: greyed + explanatory tooltip when the package has no
    published URL yet (the case until each plugin's next release); opens the
    repo/docs page otherwise (fires ``open_docs``)."""

    def get_text_color(self, object):
        if not getattr(object, "doc_url", ""):
            return muted_cell_color()

        return readable_severity_color("info")

    def get_tooltip(self, object):
        if not getattr(object, "doc_url", ""):
            return "Documentation link available after the plugin's next release."

        return "Open documentation"

    def on_click(self, object):
        if getattr(object, "doc_url", ""):
            object.open_docs = True


class VersionSelectColumn(EnumSelectColumn):
    """Version dropdown gated while a background plugin job is active or the
    source channel cannot be queried."""

    def is_editable(self, object):
        if getattr(object, "busy", False) or getattr(object, "locked", False):
            return False

        state = getattr(object, "check_state", "")

        return state not in (
            INSTALLED_STATE_SIGN_IN_REQUIRED,
            INSTALLED_STATE_UNKNOWN_SOURCE,
        )

    def get_text_color(self, object):
        if getattr(object, "busy", False) or getattr(object, "locked", False):
            return muted_cell_color()

        return super().get_text_color(object)

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        if getattr(object, "locked", False):
            return getattr(object, "lock_tooltip", "") or lock_tooltip_for_channel(
                getattr(object, "channel_url", "")
            )

        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return "Sign in to view available versions."

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return "Source channel unknown."

        return ""


class UpgradeColumn(_PluginGlyphColumn):
    """Per-row status/action glyph: upgrade when newer exists, lock (click to
    sign in) when credentials are required, warning when offline or unknown,
    and muted check/upgrade when current. Never claims an unchecked row is up
    to date."""

    def get_value(self, object):
        if getattr(object, "locked", False):
            return ICON_LOCK

        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return ICON_LOCK

        if state == INSTALLED_STATE_OFFLINE:
            return ICON_SYNC_PROBLEM

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return ICON_WARNING

        if object.upgrade_available():
            return ICON_UPGRADE

        return ICON_CHECK

    def get_text_color(self, object):
        if getattr(object, "busy", False):
            return muted_cell_color()

        # The lock is the row's Sign in action, so it keeps the actionable colour.
        if getattr(object, "locked", False):
            return super().get_text_color(object)

        state = getattr(object, "check_state", "")

        if state in (INSTALLED_STATE_SIGN_IN_REQUIRED, INSTALLED_STATE_OFFLINE):
            return readable_severity_color("warning")

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return muted_cell_color()

        if object.upgrade_available():
            return readable_severity_color("success")

        return muted_cell_color()

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        if getattr(object, "locked", False):
            return sign_in_action_tooltip(object)

        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return "Sign in required — click to sign in to this channel"

        if state == INSTALLED_STATE_OFFLINE:
            return "Offline · could not check for updates"

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return "Source unknown · updates unavailable"

        if object.upgrade_available():
            return f"Update to {object.available_versions[0]}"

        return "Up to date"

    def on_click(self, object):
        if getattr(object, "busy", False):
            return

        if getattr(object, "locked", False):
            click_lock(object)

            return

        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            object.sign_in = True

            return

        if object.upgrade_available():
            object.upgrade = True


class UninstallColumn(_PluginGlyphColumn):
    """Uninstall glyph gated only while a background plugin job is active —
    always available even when authentication fails or the channel is offline."""

    def get_text_color(self, object):
        if getattr(object, "busy", False):
            return muted_cell_color()

        return super().get_text_color(object)

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        name = getattr(object, "label", "") or getattr(object, "name", "plugin")

        return f"Uninstall {name}"

    def on_click(self, object):
        if not getattr(object, "busy", False):
            object.uninstall = True


installed_table_editor = TableEditor(
    columns=[
        LockedRowTextColumn(name="name", label="Package", editable=False),
        SourceColumn(name="source_label", label="Source", editable=False),
        VersionSelectColumn(
            name="version", label="Version", values_name="available_versions", width=90
        ),
        DocColumn(name="doc_url", label="Docs", glyph=ICON_DESCRIPTION),
        UpgradeColumn(name="dist_name", label="Status", glyph=ICON_UPGRADE),
        UninstallColumn(name="manifest_name", label="Remove", glyph=ICON_DELETE),
    ],
    editable=True,
    sortable=False,
    auto_size=True,
    show_column_labels=True,
    selected="installed_selected",  # drives the details pane
    selection_mode="row",
)
