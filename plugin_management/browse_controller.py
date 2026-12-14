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
import weakref

# Enthought library imports.
from pyface.api import GUI
from pyface.tasks.api import Task
from traits.api import Any, Bool, Instance, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import (
    YES,
    confirm,
    escape_html_multiline,
    information,
)
from microdrop_application.dialogs.pyface_wrapper import (
    error as error_dialog,
)

# Microdrop utils imports.
from microdrop_utils.icon_toolbar import style_icon_toolbar
from microdrop_utils.threaded_progress import run_with_cancellable_wait
from microdrop_utils.traitsui_qt_helpers import SafeCancelTableController

# Local imports.
from . import package_installer
from .browse_channels_model import ChannelUrlEntry
from .browse_qt_helpers import (
    configure_channel_tab_strip,
    copy_to_clipboard,
    find_channel_tab_widget,
    show_channel_overflow_menu,
    sync_channel_tabs,
)
from .browse_view import add_channel_view
from .channels import (
    CREDENTIALS_IN_CHANNEL_URL_MESSAGE,
    channel_host,
    normalize_channel_url,
)
from .consts import PLUGIN_CHANNEL_URL
from .errors import ChannelAccessError, ChannelNotFoundError, InstallError
from .job_runner import PluginJobRunner
from .plugin_dependencies import normalize_package_name
from .relaunch import finish_change
from .tab_requests import TabRequestRunner

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Maximum installed plugin names listed in the sign-out warning before
#: collapsing the remainder into "and N more".
_MAX_SIGN_OUT_PLUGINS_LISTED = 5


def _consent_html(pkg):
    name = escape_html_multiline(pkg.name)
    deps = (
        ", ".join(escape_html_multiline(d) for d in pkg.raw.get("depends", []))
        or "none"
    )

    return (
        f"<b>{name}</b> (v{escape_html_multiline(pkg.version)})<br><br>"
        f"Dependencies: {deps}<br><br>"
        f"<b>Warning:</b> installing runs third-party code that has not been "
        f"verified. Only install plugins you trust.<br><br>Install this plugin?"
    )


def _installed_plugins_on_host(host):
    """Sorted names of installed non-public plugins whose source channel lives
    on ``host``."""
    if not host:
        return []

    plugin_names = {
        normalize_package_name(name): name
        for name in package_installer.installed_plugin_dists()
    }

    if not plugin_names:
        return []

    try:
        pkg_channels = package_installer.installed_package_channels()
    except InstallError as e:
        logger.warning(f"could not read installed package channels: {e}")

        return []

    public = normalize_channel_url(PLUGIN_CHANNEL_URL)
    affected = []

    for pkg_name, url in pkg_channels.items():
        norm = normalize_package_name(pkg_name)

        if norm not in plugin_names:
            continue

        if normalize_channel_url(url) == public:
            continue

        if channel_host(url) == host:
            affected.append(plugin_names[norm])

    return sorted(set(affected))


def _sign_out_message(host, affected_plugins):
    """Confirmation HTML for signing out of ``host``."""
    escaped_host = escape_html_multiline(host)
    base = (
        f"Sign this computer out of <b>{escaped_host}</b>? This signs out of "
        f"every channel on {escaped_host}, not only this one."
    )

    if not affected_plugins:
        return base

    shown = affected_plugins[:_MAX_SIGN_OUT_PLUGINS_LISTED]
    extra = len(affected_plugins) - len(shown)
    listed = ", ".join(escape_html_multiline(name) for name in shown)

    if extra > 0:
        listed = f"{listed}, and {extra} more"

    return (
        f"{base}<br><br>"
        f"Installed plugins from {escaped_host}: <b>{listed}</b>. "
        f"They cannot be updated or removed, and other plugin changes may "
        f"fail, until you sign in to {escaped_host} again."
    )


def _remove_channel_message(tab, in_use):
    """Confirmation HTML for removing ``tab`` from Browse Plugins."""
    title = escape_html_multiline(tab.title)
    message = (
        f"Remove the channel <b>{title}</b> from Browse Plugins? Plugins "
        f"already installed from it stay installed."
    )

    if in_use:
        message = (
            f"{message} Because a plugin from it is still installed, this "
            f"tab will reappear next time you open Browse Plugins so you can "
            f"still sign in to it."
        )

    return message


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
        style_icon_toolbar(self._control)
        self._setup_channel_tabs(info)

        if self.model.selected_tab is not None and not self.model.selected_tab.loaded:
            self._load(self.model.selected_tab, message="Loading plugins…")

        return True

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

    @observe("model:tabs,model:tabs:items,model:tabs:items:access_state")
    def _on_tab_strip_state_changed(self, event):
        if self._closed or self._tab_widget is None:
            return

        GUI.invoke_later(self._sync_channel_tabs)

    @observe("model:tabs:items:open_menu")
    def _on_open_menu(self, event):
        tab = event.object
        GUI.invoke_later(self._show_overflow_menu, tab)

    def _show_overflow_menu(self, tab):
        if self._closed or tab not in self.model.tabs:
            return

        show_channel_overflow_menu(
            tab,
            parent=self._control,
            on_copy_url=lambda t: copy_to_clipboard(t.channel_url),
            on_sign_out=self._sign_out,
            on_remove_channel=self._remove_channel,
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

    def _fetch_failed(self, tab, e):
        if isinstance(e, ChannelAccessError):
            tab.show_access_error()

            return

        if isinstance(e, ChannelNotFoundError):
            tab.show_not_found(str(e))

            return

        error_dialog(parent=None, title="Could not load plugins", message=str(e))

    # --- channels ---------------------------------------------------------

    def add_channel(self, info):
        """Ask for a channel URL and add a tab for it; the new tab is shown,
        which lists it. On an invalid URL, show the error and reopen the
        dialog with the typed text (cleared if it carried credentials)."""
        url = ""

        while True:
            entry = ChannelUrlEntry(url=url)
            ui = entry.edit_traits(view=add_channel_view, kind="livemodal")

            if not ui.result:
                return

            try:
                self.model.add_channel(entry.url)

                return
            except ValueError as e:
                error_dialog(parent=None, title="Cannot add channel", message=str(e))
                url = "" if str(e) == CREDENTIALS_IN_CHANNEL_URL_MESSAGE else entry.url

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
            on_success=lambda result: self._after_fetch(tab, result),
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

    def _sign_in_with_browser(self, tab):
        """Sign in to the tab's host in the browser on a worker (pixi waits,
        up to its timeout, for the browser to finish), then list the channel
        again. Cancellable and not stay-on-top so the browser stays usable."""
        run_with_cancellable_wait(
            tab.do_sign_in_with_browser,
            title="Signing in",
            message=f"Finish signing in to {tab.host} in your web browser…",
            on_success=lambda result: self._after_fetch(tab, result),
            on_error=lambda e: self._sign_in_failed(tab, e, by_browser=True),
            on_late_success=lambda result: self._after_late_browser_sign_in(
                tab, result
            ),
        )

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
            tab.do_sign_out,
            message=f"Signing out of {tab.host}…",
            on_success=lambda result: self._after_fetch(tab, result),
            on_error=lambda e: self._fetch_failed(tab, e),
        )

    # --- install ----------------------------------------------------------

    def install_selected(self, info):
        tab = self.model.selected_tab
        pkg = tab.selected

        if pkg is None:
            information(
                parent=None, title="No selection", message="Select a plugin to install."
            )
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
