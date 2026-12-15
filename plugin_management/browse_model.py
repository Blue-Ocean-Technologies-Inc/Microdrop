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
formats a package's human-readable and technical metadata for the details
panel, and delegates fetch/install/sign-in to ``package_installer`` and
``channel_auth``. No Qt, no dialogs, no threading — the controller owns those.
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
    format_combined_details_html,
    format_details_html,
    format_metadata_html,
    format_summary_html,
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
from plugin_management.browse_rows import (
    AvailablePackage,
    build_package_rows,
    derive_access_state,
    derive_availability_state,
    format_package_count,
)
from plugin_management.channels import (
    channel_host,
    channel_name,
    normalize_channel_url,
)
from plugin_management.consts import (
    CHANNEL_ACCESS_CREDENTIALS_REJECTED,
    CHANNEL_ACCESS_PUBLIC,
    CHANNEL_ACCESS_SIGN_IN_REQUIRED,
    CHANNEL_ACCOUNT_REJECTED_MESSAGE,
    CHANNEL_ADDRESS_HINT,
    CHANNEL_AVAILABILITY_BROWSER_PENDING,
    CHANNEL_AVAILABILITY_NOT_FOUND,
    CHANNEL_AVAILABILITY_OFFLINE,
    CHANNEL_AVAILABILITY_OK,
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

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_COPY, ICON_EXPAND_LESS, ICON_EXPAND_MORE

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

__all__ = [
    "AvailablePackage",
    "BrowsePluginsModel",
    "_DETAILS_CSS",
    "_format_size",
    "_format_timestamp",
    "_version_key",
    "format_details_html",
]


class BrowsePluginsModel(HasTraits):
    """The packages available in one channel — one Browse Plugins tab — plus
    its fetch/install/sign-in operations."""

    channel_url = Str(PLUGIN_CHANNEL_URL)
    packages = List(Instance(AvailablePackage))
    filtered_packages = List(Instance(AvailablePackage))
    selected = Instance(AvailablePackage)

    #: Search query filtering ``packages`` into ``filtered_packages``.
    search_query = Str()
    has_search_query = Bool(False)
    clear_search = Button()

    #: Package count label shown beside the search input.
    package_count_label = Str()

    #: Theme CSS injected by the controller for HTML details rendering.
    details_css = Str()

    #: Legacy full HTML details (kept for existing tests and callers).
    details_text = Str()

    #: Single-scroll combined HTML details (summary + optional metadata).
    details_html = Str()

    #: Human-readable details shown at the top of the details pane.
    details_summary_html = Str()

    #: Technical metadata (build id, hashes, raw URL) shown when expanded.
    details_metadata_html = Str()

    #: Whether the technical Package metadata group is expanded.
    metadata_expanded = Bool(False)
    metadata_toggle_glyph = Str(ICON_EXPAND_MORE)
    metadata_toggle_label = Str("Package metadata")
    toggle_metadata = Button()

    stale = Bool(False)

    #: The tab label: "MicroDrop" for the public channel, else its short name.
    title = Property(Str, observe="channel_url")

    #: Label shown on the tab strip; may be disambiguated by BrowseChannelsModel.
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

    #: True ONLY when a sign-in in this app succeeded for this channel's host.
    authenticated = Bool(False)

    #: True when the most recent sign-in attempt was rejected by the channel.
    credentials_rejected = Bool(False)

    #: True when the channel answered HTTP 404 (not found).
    not_found = Bool(False)

    #: Stable channel identity state driving the tab badge glyph.
    access_state = Str(CHANNEL_ACCESS_PUBLIC)

    #: Transient availability state (never replaces the identity glyph).
    availability_state = Str(CHANNEL_AVAILABILITY_OK)
    availability_line = Str()

    #: Single-line status text shown beside the channel name in the header.
    status_line = Str("Public channel")
    status_is_muted = Bool(True)
    status_is_success = Bool(False)
    status_is_warning = Bool(False)
    status_is_error = Bool(False)
    status_is_info = Bool(False)

    #: Visibility flags for contextual inline panels and empty/error states.
    show_auth_panel = Bool(False)
    show_token_field = Bool(False)
    show_token_input = Bool(False)
    show_offline_banner = Bool(False)
    show_not_found_banner = Bool(False)
    show_browser_pending_banner = Bool(False)
    show_status_surface = Bool(False)
    show_browser_body = Bool(True)
    show_table = Bool(False)
    show_empty_state = Bool(False)
    empty_state_message = Str()
    all_installed_notice = Str()
    has_fetch_error = Bool(False)
    fetch_error_message = Str()
    has_selection = Bool(False)
    show_no_selection = Bool(True)

    #: Contextual install button label in the details pane.
    install_button_label = Str("Install")
    can_install_selection = Bool(False)
    busy = Bool(False)
    install_current = Button()

    #: Toggle label and glyph for expanding/collapsing the masked token field.
    token_toggle_glyph = Str(ICON_EXPAND_MORE)
    token_toggle_label = Str("Use an access token")
    auth_scope_note = Str()
    not_found_guidance = Str(CHANNEL_ADDRESS_HINT)

    #: Header and banner action buttons.
    refresh_channel = Button()
    copy_url = Button()
    copy_url_glyph = Str(ICON_COPY)
    retry_fetch = Button("Retry")
    cancel_browser_sign_in = Button("Cancel")
    toggle_token_panel = Button()

    #: Inline status line shown on the tab while ``loading`` is True.
    loading_message = Str()

    #: Inline notice shown on the tab when offline and showing cached packages.
    stale_message = Str()

    #: True while an added channel refused its listing (HTTP 401/403).
    needs_sign_in = Bool(False)

    #: Why the tab asks for a token, or why nothing is listed (HTTP 404).
    access_message = Str()

    #: The token being typed. Never saved, logged or put in a message.
    token = Password(transient=True)
    paste_token = Button()

    sign_in = Button("Sign in")
    host = Property(Str, observe="channel_url")
    browser_sign_in_available = Property(Bool, observe="channel_url")
    sign_in_with_browser = Button("Sign in with browser")
    sign_out = Button("Sign out")
    remove_channel = Button("Remove channel")
    open_menu = Button()

    #: Raw channel payload kept so rows rebuild when installed state changes.
    _channel_data = List(Dict)

    def _tab_label_default(self):
        return self.title

    def traits_init(self):
        self._refresh_access_state()
        self._apply_search_filter()

    @observe("toggle_token_panel")
    def _on_toggle_token_panel(self, event):
        self.show_token_field = not self.show_token_field
        self.token_toggle_glyph = (
            ICON_EXPAND_LESS if self.show_token_field else ICON_EXPAND_MORE
        )
        self.token_toggle_label = (
            "Hide access token" if self.show_token_field else "Use an access token"
        )
        self.show_token_input = self.show_auth_panel and (
            self.show_token_field or not self.browser_sign_in_available
        )

    @observe("toggle_metadata")
    def _on_toggle_metadata(self, event):
        self.metadata_expanded = not self.metadata_expanded
        self.metadata_toggle_glyph = (
            ICON_EXPAND_LESS if self.metadata_expanded else ICON_EXPAND_MORE
        )

    @observe(
        "channel_url,loading,loading_message,stale,needs_sign_in,not_found,"
        "credentials_rejected,browser_sign_in_pending,loaded,authenticated,"
        "show_token_field,has_fetch_error"
    )
    def _on_access_inputs_changed(self, event):
        self._refresh_access_state()

    def _refresh_access_state(self):
        """Derive stable ``access_state`` and transient ``availability_state``."""
        state, line, tone = derive_access_state(self)
        avail_state, avail_line, _avail_tone = derive_availability_state(self)
        self.access_state = state
        self.availability_state = avail_state
        self.availability_line = avail_line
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
        self.show_offline_banner = avail_state == CHANNEL_AVAILABILITY_OFFLINE
        self.show_not_found_banner = avail_state == CHANNEL_AVAILABILITY_NOT_FOUND
        self.show_browser_pending_banner = (
            avail_state == CHANNEL_AVAILABILITY_BROWSER_PENDING
        )
        self.show_status_surface = (
            self.show_auth_panel
            or self.show_browser_pending_banner
            or self.show_not_found_banner
            or self.show_offline_banner
        )
        self.show_browser_body = not (
            self.show_auth_panel
            or self.show_not_found_banner
            or self.show_browser_pending_banner
            or self.has_fetch_error
        )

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

        self._refresh_list_visibility()

    @observe("clear_search")
    def _on_clear_search(self, event):
        self.search_query = ""

    @observe("packages,search_query")
    def _on_packages_or_search_changed(self, event):
        self._apply_search_filter()

    def _apply_search_filter(self):
        query = self.search_query.strip().lower()
        self.has_search_query = bool(query)

        if query:
            matched = [pkg for pkg in self.packages if query in pkg.name.lower()]
        else:
            matched = list(self.packages)

        self.filtered_packages = matched
        self.package_count_label = (
            format_package_count(len(self.packages), len(matched), self.search_query)
            if self.loaded and self.show_browser_body
            else ""
        )

        if self.selected is not None and self.selected not in matched:
            self.selected = None

        self._refresh_list_visibility()

    def _refresh_list_visibility(self):
        has_rows = bool(self.filtered_packages)
        self.show_table = self.show_browser_body and has_rows
        self.show_empty_state = (
            self.show_browser_body and self.loaded and not self.loading and not has_rows
        )

        if not self.show_empty_state:
            self.empty_state_message = ""
        elif self.search_query.strip():
            self.empty_state_message = (
                f'No plugins match "{self.search_query.strip()}".'
            )
        else:
            self.empty_state_message = "This channel has no plugins yet."

        if (
            self.show_browser_body
            and self.loaded
            and self.packages
            and all(pkg.installed for pkg in self.packages)
        ):
            self.all_installed_notice = (
                "All plugins in this channel are already installed."
            )
        else:
            self.all_installed_notice = ""

        self.has_selection = self.selected is not None
        self.show_no_selection = self.show_browser_body and self.selected is None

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
        """True for the public MicroDrop channel, which never asks for a token."""
        return normalize_channel_url(self.channel_url) == normalize_channel_url(
            PLUGIN_CHANNEL_URL
        )

    def _read_installed_state(self):
        """Return ``(installed_dists, installed_channels)`` for row markers."""
        installed_dists = package_installer.installed_plugin_dists()

        try:
            installed_channels = package_installer.installed_package_channels()
        except InstallError as e:
            logger.warning(f"could not read installed package channels: {e}")
            installed_channels = {}

        return installed_dists, installed_channels

    def fetch_data(self):
        """Worker-thread safe: return (packages, stale). Does NOT touch traits."""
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
        """Worker-thread safe: verify ``token`` against the channel and save it."""
        packages = channel_auth.verify_and_sign_in(
            self.channel_url, token, package_installer.search_channel
        )

        return packages, False

    def do_sign_in_with_browser(self, cancel=None):
        """Worker-thread safe: sign in to the channel's host in the browser."""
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

    def remove_host_credential(self):
        """Worker-thread safe: remove the credential of the channel's host."""
        channel_auth.sign_out_of_channel(self.channel_url)

    def do_sign_out(self):
        """Worker-thread safe: remove the credential of the channel's host."""
        self.remove_host_credential()

        return self.fetch_data()

    def take_token(self):
        """GUI thread: return the typed token, stripped, and clear the field."""
        token = self.token.strip()
        self.token = ""

        return token

    def show_access_error(self, after_sign_in=False, after_browser_sign_in=False):
        """GUI thread: the channel refused its listing — ask for a sign-in."""
        self._channel_data = []
        self.packages = []
        self.selected = None
        self.loaded = True
        self.loading = False
        self.loading_message = ""
        self.stale = False
        self.stale_message = ""
        self.has_fetch_error = False
        self.fetch_error_message = ""
        self.not_found = False
        self.authenticated = False
        self.browser_sign_in_pending = False
        self.credentials_rejected = bool(after_sign_in or after_browser_sign_in)
        self.needs_sign_in = True

        if after_browser_sign_in:
            self.access_message = CHANNEL_ACCOUNT_REJECTED_MESSAGE
        elif after_sign_in:
            self.show_token_field = True
            self.token_toggle_glyph = ICON_EXPAND_LESS
            self.token_toggle_label = "Hide access token"
            self.access_message = CHANNEL_TOKEN_REJECTED_MESSAGE
        elif self.browser_sign_in_available:
            self.access_message = CHANNEL_BROWSER_SIGN_IN_MESSAGE
        else:
            self.access_message = CHANNEL_SIGN_IN_MESSAGE

    def show_not_found(self, message):
        """GUI thread: nothing is at the channel's address."""
        self._channel_data = []
        self.packages = []
        self.selected = None
        self.loaded = True
        self.loading = False
        self.loading_message = ""
        self.stale = False
        self.stale_message = ""
        self.has_fetch_error = False
        self.fetch_error_message = ""
        self.not_found = True
        self.credentials_rejected = False
        self.browser_sign_in_pending = False
        self.needs_sign_in = False
        self.access_message = message

    def show_fetch_error(self, message):
        """GUI thread: show a centered error explanation with Retry when no
        usable package list exists."""
        self._channel_data = []
        self.packages = []
        self.selected = None
        self.loaded = True
        self.loading = False
        self.loading_message = ""
        self.has_fetch_error = True
        self.fetch_error_message = message

    def mark_for_reload(self):
        """GUI thread: clear any sign-in prompt and mark the tab unloaded."""
        self.loaded = False
        self.loading = False
        self.loading_message = ""
        self.stale = False
        self.stale_message = ""
        self.has_fetch_error = False
        self.fetch_error_message = ""
        self.not_found = False
        self.credentials_rejected = False
        self.browser_sign_in_pending = False
        self.needs_sign_in = False
        self.access_message = ""

    @observe("selected,selected:version,details_css,metadata_expanded")
    def _update_details(self, event):
        """Fill the details pane for the selected row (blank when none)."""
        pkg = self.selected
        self.has_selection = pkg is not None
        self.show_no_selection = self.show_browser_body and pkg is None

        if pkg is None:
            self.details_text = ""
            self.details_html = ""
            self.details_summary_html = ""
            self.details_metadata_html = ""
            self.can_install_selection = False
            self.install_button_label = "Install"

            return

        record = pkg.selected_record()
        self.details_text = format_details_html(record, stylesheet=self.details_css)
        self.details_summary_html = format_summary_html(
            record,
            channel_label=self.title,
            status_text=pkg.status_text,
            version=pkg.version,
            stylesheet=self.details_css,
        )
        self.details_metadata_html = format_metadata_html(
            record, stylesheet=self.details_css
        )
        self.details_html = format_combined_details_html(
            record,
            channel_label=self.title,
            status_text=pkg.status_text,
            version=pkg.version,
            include_metadata=self.metadata_expanded,
            stylesheet=self.details_css,
        )
        self.can_install_selection = not pkg.installed
        self.install_button_label = (
            f"Install {pkg.version}" if pkg.version else "Install"
        )

    def set_packages(self, data, stale):
        """GUI thread: build one row per package + installed/update markers."""
        self.stale = stale
        self.stale_message = "Offline, showing cached packages." if stale else ""
        self._channel_data = list(data)
        self.has_fetch_error = False
        self.fetch_error_message = ""
        self.not_found = False
        self.credentials_rejected = False
        self.browser_sign_in_pending = False
        self.needs_sign_in = False
        self.access_message = ""
        self.loaded = True
        self.loading = False
        self.loading_message = ""
        self.packages = self._rows_from(data)

    def drop_installed(self):
        """GUI thread: rebuild the rows against the CURRENT installed set
        without re-fetching."""
        keep = self.selected.name if self.selected else ""
        self.packages = self._rows_from(self._channel_data)
        self.selected = next((p for p in self.packages if p.name == keep), None)

    def _rows_from(self, data):
        """One AvailablePackage per channel package name, with Installed /
        Update available markers."""
        installed_dists, installed_channels = self._read_installed_state()

        return build_package_rows(
            data, self.channel_url, installed_dists, installed_channels
        )

    def do_install(self, name, version=None):
        """Worker-thread safe: install the package via package_installer."""
        return package_installer.install_from_channel(
            name, self.channel_url, version=version
        )
