# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Controller of the tabbed Browse Plugins window: list each channel when its
tab is first shown, install the selected package of the shown tab, add and
remove channels, and sign in to a channel that refused access or out of its
host. The models hold state/logic; this holds the flow (dialogs,
worker-thread progress).

Worker callables (fetch_data / do_install / do_sign_in /
do_sign_in_with_browser / do_sign_out) must not touch model traits — they
return data and the GUI-thread callbacks apply it (models are
mutated on the GUI thread only). The token is taken out of its field before
the worker starts and is never put into a message here."""

# Standard library imports.
import threading
import weakref

# Enthought library imports.
from pyface.api import GUI
from pyface.qt import QtCore, QtWidgets
from pyface.tasks.api import Task
from traits.api import Any, Bool, Dict, Instance, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import (
    YES,
    confirm,
    information,
)
from microdrop_application.dialogs.pyface_wrapper import (
    error as error_dialog,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_CHECK, ICON_COPY, ICON_MORE_VERT

# Microdrop utils imports.
from microdrop_utils.threaded_progress import CancelHandle
from microdrop_utils.traitsui_qt_helpers import SafeCancelTableController

# Local imports.
from . import package_installer
from .browse_channels_model import ChannelUrlEntry
from .browse_messages import (
    consent_html as _consent_html,
)
from .browse_messages import (
    installed_plugins_on_host as _installed_plugins_on_host,
)
from .browse_messages import (
    remove_channel_message as _remove_channel_message,
)
from .browse_messages import (
    sign_out_message as _sign_out_message,
)
from .browse_qt_helpers import (
    apply_channel_tab_strip_style,
    configure_channel_tab_strip,
    copy_to_clipboard,
    find_channel_tab_widget,
    find_tab_button_by_glyph,
    show_channel_overflow_menu,
    sync_channel_tabs,
)
from .browse_view import add_channel_view
from .dialog_styles import html_theme_css
from .dialog_touch_theme import attach_dialog_touch_theme
from .errors import ChannelAccessError, ChannelNotFoundError
from .job_runner import PluginJobRunner
from .relaunch import finish_change
from .tab_requests import TabRequestRunner

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class BrowseChannelsController(SafeCancelTableController):
    """Lists each channel tab, installs from the shown one, and adds,
    removes and signs in to channels (``model`` is a BrowseChannelsModel)."""

    task = Instance(Task)

    #: Plugin-owned runner for background environment jobs (standalone default).
    job_runner = Instance(PluginJobRunner)

    #: True once the dialog has closed; guards against late updates/relaunch prompts.
    _closed = Bool(False)

    #: Per-tab background request runner (listings, sign-in, sign-out).
    _requests = Instance(TabRequestRunner)

    #: Underlying QTabWidget of the channel notebook (for icons, tooltips, corner).
    _tab_widget = Any()

    #: Root dialog widget, parent for the overflow menu.
    _control = Any()

    #: Footer Install QPushButton, updated with the selected package version.
    _install_button = Any()

    #: Active CancelHandle per tab id for inline browser sign-in.
    _browser_cancels = Dict()

    #: Generation counter per tab id for reverting the copied-check glyph.
    _copy_tokens = Dict()

    #: Retained Qt event filter for touch sizing, accessibility, and palette.
    _touch_theme_filter = Any()

    def __requests_default(self):
        return TabRequestRunner(get_tabs=lambda: self.model.tabs)

    def _runner(self):
        if self.job_runner is not None:
            return self.job_runner

        application = getattr(getattr(self.task, "window", None), "application", None)

        return PluginJobRunner(jobs=self.model.jobs, application=application)

    def _relaunch_if_open(self):
        controller_ref = weakref.ref(self)

        def offer(msg_html, reason):
            controller = controller_ref()

            if controller is None or controller._closed:
                return

            finish_change(controller.task, msg_html, False, reason)

        return offer

    def closed(self, info, is_ok):
        self._closed = True
        self._requests.closed = True

        if self._touch_theme_filter is not None:
            self._touch_theme_filter.detach()
            self._touch_theme_filter = None

        for handle in list(self._browser_cancels.values()):
            handle.cancel()

        self._browser_cancels.clear()
        self.model.jobs = None

    @observe("model:jobs:completed")
    def _on_job_completed(self, event):
        if self._closed:
            return

        for loaded_tab in self.model.tabs:
            if loaded_tab.loaded:
                loaded_tab.drop_installed()

    def init(self, info):
        super().init(info)  # Escape deselects instead of closing
        self._control = getattr(info.ui, "control", None)
        self._apply_details_theme()
        self._setup_channel_tabs(info)
        self._find_install_button()
        self._touch_theme_filter = attach_dialog_touch_theme(
            self._control, on_refresh=self._on_touch_or_palette_refresh
        )

        if self.model.selected_tab is not None and not self.model.selected_tab.loaded:
            self._load(self.model.selected_tab, message="Loading plugins…")

        return True

    def _on_touch_or_palette_refresh(self, touch):
        if self._closed:
            return

        self._apply_details_theme()
        apply_channel_tab_strip_style(self._tab_widget, touch=touch)
        sync_channel_tabs(self._tab_widget, self.model.tabs)

    def _find_install_button(self):
        """Locate the footer Install QPushButton so its label tracks the
        selected package version."""
        if self._control is None:
            return

        for box in self._control.findChildren(QtWidgets.QDialogButtonBox):
            for btn in box.buttons():
                if btn.text().startswith("Install"):
                    self._install_button = btn
                    self._sync_install_button_label()

                    return

    def _sync_install_button_label(self):
        if self._install_button is not None:
            self._install_button.setText(self.model.install_action_label)

    @observe("model:install_action_label")
    def _on_install_action_label_changed(self, event):
        if not self._closed:
            self._sync_install_button_label()

    def _apply_details_theme(self):
        """Inject the live-palette HTML stylesheet into every channel tab."""
        css_text = html_theme_css()

        for tab in self.model.tabs:
            tab.details_css = css_text

    def _setup_channel_tabs(self, info):
        """Configure the permanent channel tab strip, corner Add Channel button,
        and initial tab badges/tooltips."""
        self._tab_widget = find_channel_tab_widget(self._control)

        if self._tab_widget is None:
            return

        configure_channel_tab_strip(self._tab_widget, lambda: self.add_channel(info))
        sync_channel_tabs(self._tab_widget, self.model.tabs)

    def _sync_channel_tabs(self):
        if self._closed or self._tab_widget is None:
            return

        sync_channel_tabs(self._tab_widget, self.model.tabs)

        if self._touch_theme_filter is not None:
            self._touch_theme_filter.refresh()

    @observe(
        "model:tabs,model:tabs:items,model:tabs:items:access_state,"
        "model:tabs:items:availability_state"
    )
    def _on_tab_strip_state_changed(self, event):
        if self._closed or self._tab_widget is None:
            return

        self._apply_details_theme()
        GUI.invoke_later(self._sync_channel_tabs)

    @observe("model:tabs:items:open_menu")
    def _on_open_menu(self, event):
        tab = event.object
        GUI.invoke_later(self._show_overflow_menu, tab)

    def _show_overflow_menu(self, tab):
        if self._closed or tab not in self.model.tabs:
            return

        tab_index = self.model.tabs.index(tab)
        anchor = find_tab_button_by_glyph(
            self._tab_widget, tab_index, (ICON_MORE_VERT,)
        )
        show_channel_overflow_menu(
            tab,
            parent=self._control,
            on_sign_out=self._sign_out,
            on_remove_channel=self._remove_channel,
            anchor=anchor,
        )

    # --- listing ----------------------------------------------------------

    @observe("model:selected_tab")
    def _load_shown_tab(self, event):
        """List a tab the first time it is shown. Deferred: the tab change
        arrives from inside the notebook's own signal."""
        tab = event.new

        if tab is not None and not tab.loaded and not tab.loading:
            GUI.invoke_later(self._load, tab, message="Loading plugins…")

    def refresh(self, info):
        """Re-fetch the shown tab's plugin list from its channel."""
        tab = self.model.selected_tab

        if tab is None or tab.signing_in:
            return

        self._load(tab, message="Loading plugins…")

    def _run_tab_request(
        self, tab, work, *, message, on_success, on_error, droppable=True
    ):
        self._requests.run(
            tab,
            work,
            message=message,
            on_success=on_success,
            on_error=on_error,
            droppable=droppable,
        )

    def _load(self, tab, *, message):
        """Run the channel fetch on a background thread, applying the result
        on the GUI thread. Shared by first tab view and the Refresh button."""
        self._run_tab_request(
            tab,
            tab.fetch_data,
            message=message,
            on_success=lambda result: self._after_fetch(tab, result),
            on_error=lambda e: self._fetch_failed(tab, e),
        )

    def _after_fetch(self, tab, result):
        data, stale = result
        tab.set_packages(data, stale)  # GUI thread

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
        self._load(tab, message=f"Refreshing {tab.channel_name}…")

    def _fetch_failed(self, tab, e):
        if isinstance(e, ChannelAccessError):
            tab.show_access_error()

            return

        if isinstance(e, ChannelNotFoundError):
            tab.show_not_found(str(e))

            return

        if not tab.packages:
            tab.show_fetch_error(str(e))

            return

        error_dialog(parent=None, title="Could not load plugins", message=str(e))

    # --- channels ---------------------------------------------------------

    def add_channel(self, info):
        """Ask for a channel URL and add a tab for it; the new tab is shown,
        which lists it. Live validation in the dialog prevents invalid
        submissions and lets the user jump straight to an existing channel."""
        entry = ChannelUrlEntry(existing_urls=self.model._added_channel_urls())
        ui = entry.edit_traits(view=add_channel_view, kind="livemodal")

        if entry.open_existing_requested and entry.normalized_url:
            self.model.select_channel(entry.normalized_url)

            return

        if not ui.result:
            return

        try:
            self.model.add_channel(entry.url)
        except ValueError as e:
            error_dialog(parent=None, title="Cannot add channel", message=str(e))

    @observe("model:tabs:items:remove_channel")
    def _on_remove_channel(self, event):
        # Deferred: removing the tab destroys the button that fired this.
        GUI.invoke_later(self._remove_channel, event.object)

    def _remove_channel(self, tab):
        in_use = self.model.channel_in_use(tab.channel_url)
        message = _remove_channel_message(tab, in_use)

        if confirm(parent=None, title="Remove channel?", message=message) != YES:
            return

        self.model.remove_channel(tab, remove_from_manifest=False)
        channel_url = tab.channel_url
        prefs = self.model.preferences
        model_ref = weakref.ref(self.model)

        def drop_cache():
            model = model_ref()

            if model is not None:
                model._drop_channel_cache_unless_in_manifest(channel_url)

        self._runner().submit_channel_cleanup(prefs, post_cleanup=drop_cache)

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

        self._run_tab_request(
            tab,
            lambda: tab.do_sign_in(token),
            message=f"Signing in to {tab.title}…",
            on_success=lambda result: self._after_sign_in(tab, result),
            on_error=lambda e: self._sign_in_failed(tab, e),
            droppable=False,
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

    @observe("model:tabs:items:refresh_channel,model:tabs:items:retry_fetch")
    def _on_tab_refresh(self, event):
        tab = event.object

        if tab is not None and not tab.signing_in and not tab.browser_sign_in_pending:
            GUI.invoke_later(self._load, tab, message=f"Refreshing {tab.title}…")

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

        tab_index = self.model.tabs.index(tab)
        button = find_tab_button_by_glyph(
            self._tab_widget, tab_index, (ICON_COPY, ICON_CHECK)
        )

        if button is not None:
            button.setToolTip(text)
            button.setAccessibleName(text)

    @observe("model:tabs:items:paste_token")
    def _on_paste_token(self, event):
        tab = event.object

        if tab is None or tab.signing_in:
            return

        clipboard = QtWidgets.QApplication.clipboard()

        if clipboard is not None:
            text = clipboard.text().strip()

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

        tab_index = self.model.tabs.index(tab)
        page = self._tab_widget.widget(tab_index)

        if page is None:
            return

        token_tip = "Hide access token" if tab.show_token_field else "Show access token"
        meta_tip = (
            "Hide package metadata"
            if tab.metadata_expanded
            else "Show package metadata"
        )

        for button in page.findChildren(QtWidgets.QPushButton):
            tip = button.toolTip()

            if tip in ("Show access token", "Hide access token"):
                button.setToolTip(token_tip)
                button.setAccessibleName(token_tip)
            elif tip in ("Show package metadata", "Hide package metadata"):
                button.setToolTip(meta_tip)
                button.setAccessibleName(meta_tip)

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

    @observe("model:tabs:items:sign_out")
    def _on_sign_out(self, event):
        GUI.invoke_later(self._sign_out, event.object)

    def _sign_out(self, tab):
        """After confirming, remove the credential of the tab's host on a
        worker and list the channel again; a private one then asks for a
        sign-in."""
        affected = _installed_plugins_on_host(tab.host)
        message = _sign_out_message(tab.host, affected)

        if confirm(parent=None, title="Sign out?", message=message) != YES:
            return

        self._run_tab_request(
            tab,
            tab.remove_host_credential,
            message=f"Signing out of {tab.host}…",
            on_success=lambda _result: self._after_credential_removed(tab),
            on_error=lambda e: self._fetch_failed(tab, e),
        )

    # --- install ----------------------------------------------------------

    @observe("model:tabs:items:install_current")
    def _on_install_current(self, event):
        GUI.invoke_later(self._install_from_tab, event.object)

    def install_selected(self, info):
        self._install_from_tab(self.model.selected_tab)

    def _install_from_tab(self, tab):
        if tab is None or self.model.busy:
            return

        pkg = tab.selected

        if pkg is None:
            information(
                parent=None, title="No selection", message="Select a plugin to install."
            )

            return

        if pkg.installed:
            return

        consent = confirm(
            parent=None,
            title="Install Plugin?",
            message=_consent_html(pkg),
            cancel=False,
        )

        if consent != YES:
            return

        name, version, channel_url = pkg.name, pkg.version, tab.channel_url
        self._runner().submit_install(
            name,
            version,
            channel_url,
            work=lambda: package_installer.install_from_channel(
                name, channel_url, version=version
            ),
            on_relaunch_needed=self._relaunch_if_open(),
        )

    def do_close(self, info):
        info.ui.dispose()
