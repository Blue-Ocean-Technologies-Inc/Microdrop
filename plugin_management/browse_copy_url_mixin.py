# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Copy-channel-URL feedback of ``BrowseChannelsController``."""

# Enthought library imports.
from pyface.qt import QtCore
from traits.api import HasTraits, observe

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_CHECK, ICON_COPY

# Local imports.
from .browse_qt_helpers import copy_to_clipboard, set_tab_button_tooltip


class BrowseCopyUrlMixin(HasTraits):
    """Copy a tab's channel URL and flash a check mark on its button
    (needs the controller's ``model``, ``_tab_widget``, ``_closed`` and
    ``_copy_tokens``)."""

    @observe("model:tabs:items:copy_url")
    def _on_copy_url(self, event):
        tab = event.object

        if tab is None or tab not in self.model.tabs:
            return

        copy_to_clipboard(tab.channel_url)
        tab.copy_url_glyph = ICON_CHECK
        self._set_copy_button_tooltip(tab, "URL copied")

        token = self._copy_tokens.get(id(tab), 0) + 1
        self._copy_tokens[id(tab)] = token
        QtCore.QTimer.singleShot(
            1500, lambda t=tab, tok=token: self._reset_copy_feedback(t, tok)
        )

    def _reset_copy_feedback(self, tab, token):
        if self._closed or self._copy_tokens.get(id(tab)) != token:
            return

        tab.copy_url_glyph = ICON_COPY
        self._set_copy_button_tooltip(tab, "Copy channel URL")

    def _set_copy_button_tooltip(self, tab, text):
        if self._tab_widget is None or tab not in self.model.tabs:
            return

        set_tab_button_tooltip(
            self._tab_widget, self.model.tabs.index(tab), (ICON_COPY, ICON_CHECK), text
        )
