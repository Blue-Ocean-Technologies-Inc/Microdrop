# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Token and browser sign-in flow mixin for ``BrowseChannelsController``."""

# Standard library imports.
import threading

# Enthought library imports.
from pyface.api import GUI
from traits.api import HasTraits, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import error as error_dialog
from microdrop_application.dialogs.pyface_wrapper import information

# Microdrop utils imports.
from microdrop_utils.threaded_progress import CancelHandle

# Local imports.
from .browse_qt_helpers import read_clipboard_text, sync_tab_disclosure_tooltips
from .errors import ChannelAccessError, ChannelNotFoundError


class BrowseAuthMixin(HasTraits):
    """Mixin handling token sign-in, token paste, and browser sign-in for
    ``BrowseChannelsController``."""

    def _announce_credentials_changed(self, host, *, signed_out):
        """Publish sanitized ``credentials_changed`` for ``host`` if configured."""
        callback = getattr(self, "on_credentials_changed", None)

        if callback is not None:
            callback(host, signed_out=signed_out)

    def _after_sign_in(self, tab, result):
        """Mark the tab as explicitly signed in before applying fetched rows."""
        tab.authenticated = True
        self._after_fetch(tab, result)

    def _clear_host_authentication(self, host):
        """Clear confirmed sign-in on every tab sharing ``host``."""
        for sibling in self.model.tabs:
            if sibling.host == host:
                sibling.authenticated = False

    def _after_credential_removed(self, tab):
        """Clear host sign-in immediately, then re-fetch ``tab``."""
        self._clear_host_authentication(tab.host)
        self._load(tab, message=f"Refreshing {tab.title}…")

    @observe("model:tabs:items:sign_out")
    def _on_sign_out(self, event):
        GUI.invoke_later(self._sign_out, event.object)

    @observe("model:tabs:items:sign_in")
    def _on_sign_in(self, event):
        GUI.invoke_later(self._sign_in, event.object)

    def _sign_in(self, tab):
        """Sign in with the typed token on a worker, then list the channel
        again; a refused token asks again."""
        token = tab.take_token()

        if not token:
            information(
                parent=None,
                title="No token",
                message="Paste the access token for this channel first.",
            )

            return

        host = tab.host
        self._run_tab_request(
            tab,
            lambda: tab.do_sign_in(token),
            message=f"Signing in to {tab.title}…",
            on_success=lambda result: self._after_sign_in(tab, result),
            on_error=lambda e: self._sign_in_failed(tab, e),
            droppable=False,
            on_success_even_if_closed=lambda: self._announce_credentials_changed(
                host, signed_out=False
            ),
        )

    def _sign_in_failed(self, tab, e, by_browser=False):
        if isinstance(e, ChannelAccessError):
            tab.show_access_error(
                after_sign_in=not by_browser, after_browser_sign_in=by_browser
            )

            return

        if isinstance(e, ChannelNotFoundError):
            tab.show_not_found(str(e))

            return

        error_dialog(parent=None, title="Sign-in failed", message=str(e))

    @observe("model:tabs:items:sign_in_with_browser")
    def _on_sign_in_with_browser(self, event):
        GUI.invoke_later(self._sign_in_with_browser, event.object)

    @observe("model:tabs:items:paste_token")
    def _on_paste_token(self, event):
        tab = event.object

        if tab is None or tab.signing_in:
            return

        text = read_clipboard_text()

        if text:
            tab.token = text

    @observe("model:tabs:items:show_token_field,model:tabs:items:metadata_expanded")
    def _on_disclosure_toggled(self, event):
        tab = event.object

        if self._closed or self._tab_widget is None or tab not in self.model.tabs:
            return

        GUI.invoke_later(self._sync_disclosure_tooltips, tab)

    def _sync_disclosure_tooltips(self, tab):
        if self._closed or self._tab_widget is None or tab not in self.model.tabs:
            return

        sync_tab_disclosure_tooltips(
            self._tab_widget,
            self.model.tabs.index(tab),
            tab.show_token_field,
            tab.metadata_expanded,
        )

    @observe("model:tabs:items:cancel_browser_sign_in")
    def _on_cancel_browser_sign_in(self, event):
        tab = event.object
        handle = self._browser_cancels.pop(id(tab), None)

        if handle is not None:
            handle.cancel()

        tab.browser_sign_in_pending = False

    def _sign_in_with_browser(self, tab):
        """Sign in to the tab's host in the browser on a background thread,
        showing an inline 'Finish signing in in your browser' banner with
        Cancel instead of blocking the window."""
        cancel = CancelHandle()
        self._browser_cancels[id(tab)] = cancel
        tab.browser_sign_in_pending = True

        def worker():
            try:
                result = tab.do_sign_in_with_browser(cancel=cancel)
                error = None
            except Exception as exc:
                result = None
                error = exc

            GUI.invoke_later(self._finish_browser_sign_in, tab, cancel, result, error)

        threading.Thread(
            target=worker, name="plugin-browser-sign-in", daemon=True
        ).start()

    def _finish_browser_sign_in(self, tab, cancel, result, error):
        if self._browser_cancels.get(id(tab)) is cancel:
            self._browser_cancels.pop(id(tab), None)

        if error is None and result is not None:
            self._announce_credentials_changed(tab.host, signed_out=False)

        if self._closed or tab not in self.model.tabs:
            return

        tab.browser_sign_in_pending = False

        if cancel.cancelled:
            self._after_late_browser_sign_in(tab, result)

            return

        if error is not None:
            self._sign_in_failed(tab, error, by_browser=True)

            return

        if result is not None:
            self._after_sign_in(tab, result)

    def _after_late_browser_sign_in(self, tab, result):
        """GUI thread: quietly reconcile a browser sign-in that beat Cancel."""
        if result is None:
            return

        data, stale = result

        if data is not None:
            tab.set_packages(data, stale)
        else:
            tab.mark_for_reload()
