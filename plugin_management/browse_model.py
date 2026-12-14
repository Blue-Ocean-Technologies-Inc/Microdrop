# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free model for the Browse Plugins window.

Lists the packages available in one conda channel (one row per package),
formats a package's full metadata for the details panel, and delegates
fetch/install/sign-in to ``package_installer`` and ``channel_auth``. No Qt,
no dialogs, no threading — the controller owns those.
"""

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Dict,
    HasTraits,
    Instance,
    List,
    Password,
    Property,
    Str,
    observe,
)

# Microdrop package imports.
from plugin_management import channel_auth, package_installer
from plugin_management.browse_details import (
    DEFAULT_DETAILS_CSS as _DETAILS_CSS,
)
from plugin_management.browse_details import (
    format_details_html,
)
from plugin_management.browse_details import (
    format_size as _format_size,
)
from plugin_management.browse_details import (
    format_timestamp as _format_timestamp,
)
from plugin_management.browse_details import (
    version_key as _version_key,
)
from plugin_management.channels import (
    channel_host,
    channel_name,
    normalize_channel_url,
)
from plugin_management.consts import (
    CHANNEL_ACCESS_BROWSER_PENDING,
    CHANNEL_ACCESS_CREDENTIALS_REJECTED,
    CHANNEL_ACCESS_FETCHING,
    CHANNEL_ACCESS_NOT_FOUND,
    CHANNEL_ACCESS_OFFLINE,
    CHANNEL_ACCESS_PUBLIC,
    CHANNEL_ACCESS_SIGN_IN_REQUIRED,
    CHANNEL_ACCESS_SIGNED_IN,
    CHANNEL_ACCOUNT_REJECTED_MESSAGE,
    CHANNEL_ADDRESS_HINT,
    CHANNEL_BROWSER_SIGN_IN_MESSAGE,
    CHANNEL_SIGN_IN_MESSAGE,
    CHANNEL_TOKEN_REJECTED_MESSAGE,
    DEFAULT_CHANNEL_TAB_LABEL,
    PLUGIN_CHANNEL_URL,
    PREFIX_DEV_HOST,
)
from plugin_management.errors import (
    ChannelAccessError,
    ChannelNotFoundError,
    InstallError,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# Re-exported for tests and manage_model.
__all__ = [
    "AvailablePackage",
    "BrowsePluginsModel",
    "_DETAILS_CSS",
    "_format_size",
    "_format_timestamp",
    "_version_key",
    "format_details_html",
]


class AvailablePackage(HasTraits):
    """One package available in the channel: name + its metadata. ``version`` is
    the version selected for install (defaults to the latest); ``available_versions``
    lists every channel version (newest first) for the version dropdown."""

    name = Str()
    version = Str()
    available_versions = List(Str)
    raw = Dict()


class BrowsePluginsModel(HasTraits):
    """The packages available in one channel — one Browse Plugins tab — plus
    its fetch/install/sign-in operations."""

    channel_url = Str(PLUGIN_CHANNEL_URL)
    packages = List(Instance(AvailablePackage))
    selected = Instance(AvailablePackage)
    details_text = Str()
    stale = Bool(False)

    #: The tab label: "MicroDrop" for the public channel, else the channel's
    #: name (the last segment of its URL).
    title = Property(Str, observe="channel_url")

    #: Label shown on the tab strip; matches ``title`` unless disambiguated
    #: by ``BrowseChannelsModel`` when two channels share a short name.
    tab_label = Str()

    #: True for a channel the user added; the public channel stays.
    removable = Bool(False)

    #: True once a listing (live or cached) has been shown in the tab.
    loaded = Bool(False)

    #: True while a channel listing, sign-in, or sign-out request is in flight.
    loading = Bool(False)

    #: True while a token sign-in check is in flight (disables Refresh).
    signing_in = Bool(False)

    #: True while waiting for the user to finish browser sign-in.
    browser_sign_in_pending = Bool(False)

    #: True when the most recent sign-in attempt was rejected by the channel.
    credentials_rejected = Bool(False)

    #: True when the channel answered HTTP 404 (not found).
    not_found = Bool(False)

    #: Derived access state driving the tab badge icon and channel header.
    access_state = Str(CHANNEL_ACCESS_PUBLIC)

    #: Single-line status text shown beside the channel name in the header.
    status_line = Str("Public channel")

    #: Severity flags mirroring ``access_state`` for declarative header styling.
    status_is_muted = Bool(True)
    status_is_success = Bool(False)
    status_is_warning = Bool(False)
    status_is_error = Bool(False)
    status_is_info = Bool(False)

    #: Visibility flags for contextual inline panels under the channel header.
    show_auth_panel = Bool(False)
    show_token_field = Bool(False)
    show_token_input = Bool(False)
    show_offline_banner = Bool(False)
    show_not_found_banner = Bool(False)
    show_browser_pending_banner = Bool(False)

    #: Toggle label for expanding/collapsing the masked token field on prefix.dev.
    token_toggle_label = Str("Use an access token ▾")

    #: Inline scope note under the sign-in controls.
    auth_scope_note = Str()

    #: Address correction guidance shown when a channel is not found.
    not_found_guidance = Str(CHANNEL_ADDRESS_HINT)

    #: Re-fetch this channel's package list (header refresh icon button).
    refresh_channel = Button()

    #: Copy this channel's URL to the clipboard.
    copy_url = Button()

    #: Retry fetching this channel after an offline or error state.
    retry_fetch = Button("Retry")

    #: Cancel an in-flight browser sign-in.
    cancel_browser_sign_in = Button("Cancel")

    #: Expand or collapse the masked access-token row on prefix.dev.
    toggle_token_panel = Button()

    #: Inline status line shown on the tab while ``loading`` is True.
    loading_message = Str()

    #: Inline notice shown on the tab when offline and showing cached packages.
    stale_message = Str()

    #: True while an added channel refused its listing (HTTP 401/403):
    #: the tab then asks for an access token.
    needs_sign_in = Bool(False)

    #: Why the tab asks for a token, or why nothing is listed (HTTP 404).
    access_message = Str()

    #: The token being typed. Never saved, logged or put in a message; the
    #: controller takes it out (``take_token``) before signing in.
    token = Password(transient=True)

    #: Sign in with ``token`` and list the channel again.
    sign_in = Button("Sign in")

    #: The host ``pixi auth`` keeps this channel's credential under.
    host = Property(Str, observe="channel_url")

    #: True for a prefix.dev channel, which can be signed in to in the
    #: browser; the token field stays as the fallback.
    browser_sign_in_available = Property(Bool, observe="channel_url")

    #: Sign in to the channel's host in the browser and list it again.
    sign_in_with_browser = Button("Sign in with browser")

    #: Sign this computer out of the channel's host and list it again.
    sign_out = Button("Sign out")

    #: Forget this added channel (its installed plugins stay installed).
    remove_channel = Button("Remove channel")

    #: Open the channel overflow (⋮) menu (Copy URL, Sign out, Remove).
    open_menu = Button()

    #: The raw channel payload behind ``packages``, kept so the rows can be
    #: rebuilt against a CHANGED INSTALLED SET without re-fetching. An install
    #: does not change what the channel offers, only what is already installed.
    _channel_data = List(Dict)

    def _tab_label_default(self):
        return self.title

    def traits_init(self):
        self._refresh_access_state()

    @observe("toggle_token_panel")
    def _on_toggle_token_panel(self, event):
        self.show_token_field = not self.show_token_field
        self.token_toggle_label = (
            "Hide access token ▴" if self.show_token_field else "Use an access token ▾"
        )
        self.show_token_input = self.show_auth_panel and (
            self.show_token_field or not self.browser_sign_in_available
        )

    @observe(
        "channel_url,loading,stale,needs_sign_in,not_found,"
        "credentials_rejected,browser_sign_in_pending,loaded,show_token_field"
    )
    def _on_access_inputs_changed(self, event):
        self._refresh_access_state()

    def _refresh_access_state(self):
        """Derive ``access_state`` and header/banner display traits from the
        tab's current status flags."""
        if self.browser_sign_in_pending:
            state = CHANNEL_ACCESS_BROWSER_PENDING
        elif self.loading:
            state = CHANNEL_ACCESS_FETCHING
        elif self.not_found:
            state = CHANNEL_ACCESS_NOT_FOUND
        elif self.credentials_rejected:
            state = CHANNEL_ACCESS_CREDENTIALS_REJECTED
        elif self.needs_sign_in:
            state = CHANNEL_ACCESS_SIGN_IN_REQUIRED
        elif self.stale:
            state = CHANNEL_ACCESS_OFFLINE
        elif self.is_public:
            state = CHANNEL_ACCESS_PUBLIC
        elif self.loaded:
            state = CHANNEL_ACCESS_SIGNED_IN
        else:
            state = CHANNEL_ACCESS_PUBLIC

        self.access_state = state

        status_map = {
            CHANNEL_ACCESS_PUBLIC: ("Public channel", "muted"),
            CHANNEL_ACCESS_SIGNED_IN: ("✓ Signed in", "success"),
            CHANNEL_ACCESS_SIGN_IN_REQUIRED: ("Sign-in required", "warning"),
            CHANNEL_ACCESS_CREDENTIALS_REJECTED: ("Credentials rejected", "error"),
            CHANNEL_ACCESS_NOT_FOUND: ("Channel not found", "error"),
            CHANNEL_ACCESS_OFFLINE: ("Showing cached packages", "warning"),
            CHANNEL_ACCESS_FETCHING: (
                self.loading_message or "Refreshing…",
                "info",
            ),
            CHANNEL_ACCESS_BROWSER_PENDING: (
                "Finish signing in in your browser",
                "info",
            ),
        }
        line, tone = status_map[state]
        self.status_line = line
        self.status_is_muted = tone == "muted"
        self.status_is_success = tone == "success"
        self.status_is_warning = tone == "warning"
        self.status_is_error = tone == "error"
        self.status_is_info = tone == "info"

        self.show_auth_panel = state in (
            CHANNEL_ACCESS_SIGN_IN_REQUIRED,
            CHANNEL_ACCESS_CREDENTIALS_REJECTED,
        )
        self.show_token_input = self.show_auth_panel and (
            self.show_token_field or not self.browser_sign_in_available
        )
        self.show_offline_banner = state == CHANNEL_ACCESS_OFFLINE
        self.show_not_found_banner = state == CHANNEL_ACCESS_NOT_FOUND
        self.show_browser_pending_banner = state == CHANNEL_ACCESS_BROWSER_PENDING

        if self.browser_sign_in_available:
            self.auth_scope_note = (
                f"Signing in replaces the saved account for {self.host}."
            )
        elif self.host:
            self.auth_scope_note = (
                f"Signing in replaces the saved token for {self.host}."
            )
        else:
            self.auth_scope_note = ""

    def _get_title(self):
        if self.is_public:
            return DEFAULT_CHANNEL_TAB_LABEL

        return channel_name(self.channel_url)

    def _get_host(self):
        return channel_host(self.channel_url)

    def _get_browser_sign_in_available(self):
        return self.host == PREFIX_DEV_HOST

    @property
    def is_public(self):
        """True for the public MicroDrop channel, which never asks for a
        token."""
        return normalize_channel_url(self.channel_url) == normalize_channel_url(
            PLUGIN_CHANNEL_URL
        )

    def fetch_data(self):
        """Worker-thread safe: return (packages, stale). Does NOT touch traits.
        Tries the channel; on failure falls back to its app-data cache —
        except when an added channel refused access (ChannelAccessError
        propagates, so the tab can ask for a token) or was not found
        (ChannelNotFoundError propagates, so the tab can say so)."""
        try:
            return package_installer.search_channel(self.channel_url), False

        except (ChannelAccessError, ChannelNotFoundError) as e:
            if not self.is_public:
                raise

            logger.warning(f"{self.channel_url} could not be listed, using cache: {e}")

        except InstallError as e:
            logger.warning(f"channel search failed, using cached list: {e}")

        return package_installer.read_cached_index(self.channel_url), True

    def do_sign_in(self, token):
        """Worker-thread safe: verify ``token`` against the channel using a
        temporary credentials file, and save it to pixi's real credential
        store only after the listing succeeds; return (packages, False).

        A refused token (ChannelAccessError), missing channel
        (ChannelNotFoundError), or network error leaves the host's saved
        credential untouched."""
        packages = channel_auth.verify_and_sign_in(
            self.channel_url, token, package_installer.search_channel
        )

        return packages, False

    def do_sign_in_with_browser(self, cancel=None):
        """Worker-thread safe: sign in to the channel's host in the browser
        and list the channel again; return (packages, False), (None, False)
        when sign-in succeeded just as cancel arrived, or None when cancelled
        before sign-in succeeded. A channel the signed-in account still cannot
        see raises ChannelAccessError."""
        if cancel is None:
            signed_in = channel_auth.sign_in_to_channel_with_browser(self.channel_url)
        else:
            signed_in = channel_auth.sign_in_to_channel_with_browser(
                self.channel_url, cancel=cancel
            )

        if signed_in is False:
            return None

        if cancel is not None and cancel.cancelled:
            return None, False

        return package_installer.search_channel(self.channel_url), False

    def do_sign_out(self):
        """Worker-thread safe: remove the credential of the channel's host —
        for every channel on it — and list the channel again, like
        ``fetch_data``. A private channel then raises ChannelAccessError, so
        the tab asks for a sign-in."""
        channel_auth.sign_out_of_channel(self.channel_url)

        return self.fetch_data()

    def take_token(self):
        """GUI thread: return the typed token, stripped, and clear the
        field."""
        token = self.token.strip()
        self.token = ""

        return token

    def show_access_error(self, after_sign_in=False, after_browser_sign_in=False):
        """GUI thread: the channel refused its listing — empty the list and
        ask for a sign-in, saying so when one was just refused."""
        self._channel_data = []
        self.packages = []
        self.selected = None
        self.loaded = True
        self.loading = False
        self.loading_message = ""
        self.stale = False
        self.stale_message = ""
        self.not_found = False
        self.browser_sign_in_pending = False
        self.credentials_rejected = bool(after_sign_in or after_browser_sign_in)
        self.needs_sign_in = True

        if after_browser_sign_in:
            self.access_message = CHANNEL_ACCOUNT_REJECTED_MESSAGE
        elif after_sign_in:
            self.show_token_field = True
            self.token_toggle_label = "Hide access token ▴"
            self.access_message = CHANNEL_TOKEN_REJECTED_MESSAGE
        elif self.browser_sign_in_available:
            self.access_message = CHANNEL_BROWSER_SIGN_IN_MESSAGE
        else:
            self.access_message = CHANNEL_SIGN_IN_MESSAGE

    def show_not_found(self, message):
        """GUI thread: nothing is at the channel's address — empty the list
        and show ``message``, without a sign-in prompt."""
        self._channel_data = []
        self.packages = []
        self.selected = None
        self.loaded = True
        self.loading = False
        self.loading_message = ""
        self.stale = False
        self.stale_message = ""
        self.not_found = True
        self.credentials_rejected = False
        self.browser_sign_in_pending = False
        self.needs_sign_in = False
        self.access_message = message

    def mark_for_reload(self):
        """GUI thread: clear any sign-in prompt and mark the tab unloaded so
        the next visit or refresh lists it again without showing a dialog."""
        self.loaded = False
        self.loading = False
        self.loading_message = ""
        self.stale = False
        self.stale_message = ""
        self.not_found = False
        self.credentials_rejected = False
        self.browser_sign_in_pending = False
        self.needs_sign_in = False
        self.access_message = ""

    @observe("selected")
    def _update_details(self, event):
        """Auto-fill the details panel for the selected row (selection happens
        on the GUI thread). Blank when nothing is selected."""
        self.details_text = (
            format_details_html(self.selected.raw) if self.selected else ""
        )

    def set_packages(self, data, stale):
        """GUI thread: build one row per package + flags."""
        self.stale = stale
        self.stale_message = "Offline, showing cached packages." if stale else ""
        self._channel_data = list(data)
        self.packages = self._rows_from(data)
        self.loaded = True
        self.loading = False
        self.loading_message = ""
        self.not_found = False
        self.credentials_rejected = False
        self.browser_sign_in_pending = False
        self.needs_sign_in = False
        self.access_message = ""

    def drop_installed(self):
        """GUI thread: rebuild the rows against the CURRENT installed set.

        Call after an install so the package just installed leaves the list.
        Deliberately does NOT re-fetch: the channel still offers exactly what
        it did a moment ago — the only thing that changed is what is installed,
        and ``_rows_from`` re-reads that itself.

        Re-selects by NAME rather than keeping the old object: ``_rows_from``
        builds fresh AvailablePackage rows every call, so an identity check
        would drop a selection that is still perfectly valid."""
        keep = self.selected.name if self.selected else ""
        self.packages = self._rows_from(self._channel_data)
        self.selected = next((p for p in self.packages if p.name == keep), None)

    def _rows_from(self, data):
        """One AvailablePackage per channel package name, **excluding packages
        already installed** (this window is for installing new ones). ``version``
        defaults to the latest; ``available_versions`` holds every channel
        version (newest first) for the dropdown."""
        installed = set(package_installer.installed_plugin_dists())
        by_name = {}
        for pkg in data:
            name = pkg.get("name")
            if not name or name in installed:
                continue
            by_name.setdefault(name, []).append(pkg)
        rows = []
        for name in sorted(by_name):
            pkgs = sorted(
                by_name[name],
                key=lambda p: _version_key(p.get("version", "")),
                reverse=True,
            )
            latest = pkgs[0]
            rows.append(
                AvailablePackage(
                    name=name,
                    version=str(latest.get("version", "")),
                    available_versions=[str(p.get("version", "")) for p in pkgs],
                    raw=latest,
                )
            )
        return rows

    def do_install(self, name, version=None):
        """Worker-thread safe: install the package (optionally a specific
        version) via package_installer (no trait mutation)."""
        return package_installer.install_from_channel(
            name, self.channel_url, version=version
        )
