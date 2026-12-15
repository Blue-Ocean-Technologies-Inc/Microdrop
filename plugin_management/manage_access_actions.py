# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Lock-glyph actions of the Manage Plugins rows: sign in, or check again."""

# Enthought library imports.
from pyface.qt.QtCore import QTimer
from traits.api import HasTraits, observe
from traits.observation.api import trait as _obs_trait


def _group_row_event(name):
    """Observe expression for ``name`` on every group row of ``model.rows``."""
    return (
        _obs_trait("model", notify=False)
        .trait("rows", optional=True, notify=False)
        .list_items(notify=False)
        .trait(name)
    )


class ManageAccessActionsMixin(HasTraits):
    """Lock-glyph actions of ``ManagePluginsController`` (needs its ``model``,
    ``_runner`` and ``_open_browse_for_channel``)."""

    @observe("model:installed_rows:items:sign_in")
    @observe(_group_row_event("sign_in"))
    def _on_row_sign_in(self, event):
        row = event.object
        QTimer.singleShot(
            0, lambda url=row.channel_url: self._open_browse_for_channel(url)
        )

    @observe("model:installed_rows:items:retry_access")
    @observe(_group_row_event("retry_access"))
    def _on_row_retry_access(self, event):
        """Ask the backend to probe the row's channel now and show the row as
        checking access again."""
        self._runner().request_channel_probe(event.object.channel_url)
        self.model.refresh_lock_states()
