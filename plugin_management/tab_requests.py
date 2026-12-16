# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Background per-tab request runner for the Browse Plugins dialog.

Runs channel listings, sign-ins, and sign-outs off the GUI thread and delivers
results back on the GUI thread, with latest-request-wins dropping for listings
and guaranteed delivery for token sign-in checks.
"""

# Standard library imports.
import threading

# Enthought library imports.
from pyface.api import GUI


class TabRequestRunner:
    """Runs background per-tab requests and delivers results on the GUI thread."""

    def __init__(self, get_tabs):
        self._get_tabs = get_tabs
        self.request_ids = {}
        self.closed = False

    def run(
        self,
        tab,
        work,
        *,
        message,
        on_success,
        on_error,
        droppable=True,
        on_success_even_if_closed=None,
    ):
        """Run ``work`` on a background thread for ``tab``.

        When ``droppable`` is True, latest-request-wins semantics drop stale
        replies. Non-droppable requests (token sign-in) supersede any listing
        in flight and always apply their result while the tab stays open.
        A successful request can also notify a caller outside the dialog.
        """
        tab_key = id(tab)
        req_id = self.request_ids.get(tab_key, 0) + 1
        self.request_ids[tab_key] = req_id
        tab.loading = True
        tab.loading_message = message

        if not droppable:
            tab.signing_in = True

        def worker():
            try:
                result = work()
                error = None
            except Exception as exc:
                result = None
                error = exc

            GUI.invoke_later(
                self._finish,
                tab,
                req_id,
                result,
                error,
                on_success,
                on_error,
                droppable,
                on_success_even_if_closed,
            )

        threading.Thread(target=worker, name="plugin-channel-list", daemon=True).start()

    def _finish(
        self,
        tab,
        req_id,
        result,
        error,
        on_success,
        on_error,
        droppable=True,
        on_success_even_if_closed=None,
    ):
        if error is None and on_success_even_if_closed is not None:
            on_success_even_if_closed()

        if self.closed or tab not in self._get_tabs():
            return

        if droppable and self.request_ids.get(id(tab)) != req_id:
            return

        if not droppable:
            tab.signing_in = False

        tab.loading = False
        tab.loading_message = ""

        if error is None:
            on_success(result)
        else:
            on_error(error)
