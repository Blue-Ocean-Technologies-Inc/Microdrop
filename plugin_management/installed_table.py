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
from microdrop_style.colors import GREY, INFO_COLOR, SUCCESS_COLOR
from microdrop_style.icons.icons import ICON_DELETE, ICON_DESCRIPTION

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import (
    EnumSelectColumn,
    GlyphActionColumn,
    ObjectColumn,
)

#: Material Symbols Outlined resolves the "upgrade" ligature (no ICON_UPGRADE
#: constant exists yet — same as ICON_DELETE = "delete").
ICON_UPGRADE = "upgrade"

_BUSY_TOOLTIP = "Wait for the current plugin change to finish."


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
    """Version dropdown gated while a background plugin job is active."""

    def is_editable(self, object):
        return not getattr(object, "busy", False)

    def get_text_color(self, object):
        if getattr(object, "busy", False):
            return GREY["dark"]

        return super().get_text_color(object)

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        return ""


class UpgradeColumn(GlyphActionColumn):
    """Upgrade glyph: success-green + click-to-fire when the channel offers a
    newer version; darker grey and inert when already up to date or while a
    plugin job is active."""

    def get_text_color(self, object):
        if getattr(object, "busy", False) or not object.upgrade_available():
            return GREY["dark"]

        return SUCCESS_COLOR

    def get_tooltip(self, object):
        if getattr(object, "busy", False):
            return _BUSY_TOOLTIP

        if object.upgrade_available():
            return f"Upgrade to {object.available_versions[0]}"

        return "Already up to date"

    def on_click(self, object):
        if not getattr(object, "busy", False) and object.upgrade_available():
            object.upgrade = True


class UninstallColumn(GlyphActionColumn):
    """Uninstall glyph gated while a background plugin job is active."""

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
        ObjectColumn(name="name", label="", editable=False),
        DocColumn(name="doc_url", label="", glyph=ICON_DESCRIPTION),
        VersionSelectColumn(
            name="version", label="", values_name="available_versions", width=90
        ),
        UpgradeColumn(name="dist_name", label="", glyph=ICON_UPGRADE),
        UninstallColumn(name="manifest_name", label="", glyph=ICON_DELETE),
    ],
    editable=True,
    sortable=False,
    auto_size=True,
    show_column_labels=False,  # glyphs + package name are self-explanatory
    selected="installed_selected",  # drives the details pane
    selection_mode="row",
)
