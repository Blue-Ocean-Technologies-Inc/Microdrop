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
from microdrop_style.colors import GREY, INFO_COLOR, SUCCESS_COLOR, WARNING_COLOR
from microdrop_style.icons.icons import (
    ICON_DELETE,
    ICON_DESCRIPTION,
    ICON_LOCK,
    ICON_WARNING,
)

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import (
    EnumSelectColumn,
    GlyphActionColumn,
    ObjectColumn,
)

# Local imports.
from .consts import (
    INSTALLED_STATE_OFFLINE,
    INSTALLED_STATE_SIGN_IN_REQUIRED,
    INSTALLED_STATE_UNKNOWN_SOURCE,
)

#: Material Symbols Outlined resolves the "upgrade" ligature (no ICON_UPGRADE
#: constant exists yet — same as ICON_DELETE = "delete").
ICON_UPGRADE = "upgrade"

_BUSY_TOOLTIP = "Wait for the current plugin change to finish."


class SourceColumn(ObjectColumn):
    """Provenance column showing the short channel name and full URL tooltip."""

    def get_value(self, object):
        state = getattr(object, "check_state", "")
        label = getattr(object, "source_label", "") or "Unknown source"

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return f"🔒 {label}"

        if state == INSTALLED_STATE_OFFLINE:
            return f"⚠ {label}"

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return "Unknown source"

        return label

    def get_text_color(self, object):
        state = getattr(object, "check_state", "")

        if state in (
            INSTALLED_STATE_SIGN_IN_REQUIRED,
            INSTALLED_STATE_OFFLINE,
            INSTALLED_STATE_UNKNOWN_SOURCE,
        ):
            return WARNING_COLOR

        return super().get_text_color(object)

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


class DocColumn(GlyphActionColumn):
    """Documentation glyph: greyed + explanatory tooltip when the package has no
    published URL yet (the case until each plugin's next release); opens the
    repo/docs page otherwise (fires ``open_docs``)."""

    def get_text_color(self, object):
        if not getattr(object, "doc_url", ""):
            return GREY["dark"]

        return INFO_COLOR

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
        if getattr(object, "busy", False):
            return False

        state = getattr(object, "check_state", "")

        return state not in (
            INSTALLED_STATE_SIGN_IN_REQUIRED,
            INSTALLED_STATE_UNKNOWN_SOURCE,
        )

    def get_text_color(self, object):
        if getattr(object, "busy", False):
            return GREY["dark"]

        return super().get_text_color(object)

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return "Sign in to view available versions."

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return "Source channel unknown."

        return ""


class UpgradeColumn(GlyphActionColumn):
    """Per-row status/action glyph: upgrade when newer exists, lock (click to
    sign in) when credentials are required, warning when offline or unknown,
    and muted check/upgrade when current. Never claims an unchecked row is up
    to date."""

    def get_value(self, object):
        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return ICON_LOCK

        if state in (INSTALLED_STATE_OFFLINE, INSTALLED_STATE_UNKNOWN_SOURCE):
            return ICON_WARNING

        return self.glyph

    def get_text_color(self, object):
        if getattr(object, "busy", False):
            return GREY["dark"]

        state = getattr(object, "check_state", "")

        if state in (INSTALLED_STATE_SIGN_IN_REQUIRED, INSTALLED_STATE_OFFLINE):
            return WARNING_COLOR

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return GREY["dark"]

        if object.upgrade_available():
            return SUCCESS_COLOR

        return GREY["dark"]

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            return "Sign in required — click to sign in to this channel"

        if state == INSTALLED_STATE_OFFLINE:
            return "Offline — could not check for updates"

        if state == INSTALLED_STATE_UNKNOWN_SOURCE:
            return "Source channel unknown — could not check for updates"

        if object.upgrade_available():
            return f"Upgrade to {object.available_versions[0]}"

        return "Up to date"

    def on_click(self, object):
        if getattr(object, "busy", False):
            return

        state = getattr(object, "check_state", "")

        if state == INSTALLED_STATE_SIGN_IN_REQUIRED:
            object.sign_in = True

            return

        if object.upgrade_available():
            object.upgrade = True


class UninstallColumn(GlyphActionColumn):
    """Uninstall glyph gated only while a background plugin job is active —
    always available even when authentication fails or the channel is offline."""

    def get_text_color(self, object):
        if getattr(object, "busy", False):
            return GREY["dark"]

        return super().get_text_color(object)

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        return "Uninstall plugin"

    def on_click(self, object):
        if not getattr(object, "busy", False):
            object.uninstall = True


installed_table_editor = TableEditor(
    columns=[
        ObjectColumn(name="name", label="Package", editable=False),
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
