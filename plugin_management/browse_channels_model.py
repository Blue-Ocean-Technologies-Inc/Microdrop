# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free model of the tabbed Browse Plugins window: the public channel's
tab first, then one tab per channel the user added. Adding or removing a
channel saves the list at once; a token is never part of it."""

# Standard library imports.
from urllib.parse import urlsplit

# Enthought library imports.
from traits.api import Bool, Button, HasTraits, Instance, List, Str, observe

# Local imports.
from . import external_plugins, package_installer
from .browse_model import BrowsePluginsModel
from .channels import (
    DUPLICATE_CHANNEL_MESSAGE,
    PluginChannelsPreferences,
    channel_host,
    channel_index_file,
    normalize_channel_url,
    plugin_channels_preferences,
    validate_channel_url,
)
from .consts import PLUGIN_CHANNEL_URL
from .errors import InstallError
from .jobs_model import PluginJobsModel
from .plugin_dependencies import normalize_package_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _tab_disambiguator(url):
    """Owner segment (when present) or host to disambiguate identical channel names."""
    parts = urlsplit(url)
    segments = [segment for segment in parts.path.split("/") if segment]

    if len(segments) >= 2:
        return segments[-2]

    return channel_host(url)


def _installed_plugin_channels():
    """Normalised non-public source channels of installed plugins, sorted."""
    plugin_names = {
        normalize_package_name(name)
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
    channels = set()

    for pkg_name, url in pkg_channels.items():
        if normalize_package_name(pkg_name) not in plugin_names:
            continue

        normalized = normalize_channel_url(url)

        if normalized and normalized != public:
            channels.add(normalized)

    return sorted(channels)


class ChannelUrlEntry(HasTraits):
    """Qt-free model edited by the Add Channel dialog, with live validation."""

    #: The channel URL as typed; ``BrowseChannelsModel.add_channel`` checks it.
    url = Str()

    #: Already-added channel URLs used for live duplicate detection.
    existing_urls = List(Str)

    #: Live validation state flags driving the dialog's inline preview.
    is_valid = Bool(False)
    is_duplicate = Bool(False)
    is_error = Bool(False)
    is_neutral = Bool(True)

    #: Normalised destination shown when ``is_valid`` or ``is_duplicate``.
    normalized_url = Str()

    #: Neutral hint, recognition line, duplicate notice, or inline error.
    validation_message = Str("Paste or type a conda channel address.")

    #: Paste from clipboard (handled by AddChannelHandler).
    paste_url = Button()

    #: Jump to the existing tab when the typed URL is already added.
    open_existing = Button("Open existing channel")

    #: Set True when the user clicked ``open_existing`` instead of Add/Cancel.
    open_existing_requested = Bool(False)

    def traits_init(self):
        self._validate()

    @observe("url,existing_urls")
    def _on_url_changed(self, event):
        self._validate()

    def _validate(self):
        raw = self.url.strip()

        if not raw:
            self.is_valid = False
            self.is_duplicate = False
            self.is_error = False
            self.is_neutral = True
            self.normalized_url = ""
            self.validation_message = "Paste or type a conda channel address."

            return

        try:
            normalized = validate_channel_url(raw, self.existing_urls)
        except ValueError as exc:
            message = str(exc)

            if message == DUPLICATE_CHANNEL_MESSAGE:
                self.is_valid = False
                self.is_duplicate = True
                self.is_error = False
                self.is_neutral = False
                self.normalized_url = normalize_channel_url(raw)
                self.validation_message = message
            else:
                self.is_valid = False
                self.is_duplicate = False
                self.is_error = True
                self.is_neutral = False
                self.normalized_url = ""
                self.validation_message = message

            return

        self.is_valid = True
        self.is_duplicate = False
        self.is_error = False
        self.is_neutral = False
        self.normalized_url = normalized
        self.validation_message = "Channel address recognised"


class BrowseChannelsModel(HasTraits):
    """The Browse Plugins tabs, and adding/removing channels."""

    #: The saved list of added channel URLs.
    preferences = Instance(PluginChannelsPreferences)

    #: One tab per channel: the public one first, then the added ones.
    tabs = List(Instance(BrowsePluginsModel))

    #: The tab shown; Install and Refresh act on it.
    selected_tab = Instance(BrowsePluginsModel)

    #: Shared FIFO job queue (plugin-owned in the app, standalone otherwise).
    jobs = Instance(PluginJobsModel)

    #: Mirrored from ``jobs.busy`` so TraitsUI ``enabled_when``/``visible_when`` react.
    busy = Bool(False)

    #: Mirrored from ``jobs.status_text`` for the inline status line.
    status_text = Str()

    #: True while the shown tab has a token sign-in in flight (gates Refresh).
    selected_tab_signing_in = Bool(False)

    #: True when the footer Install button may act on the selected row.
    can_install_selected = Bool(False)

    #: Version-aware label for the footer Install button (e.g. "Install 2.1.0").
    install_action_label = Str("Install")

    def _jobs_default(self):
        return PluginJobsModel()

    def traits_init(self):
        if self.jobs is not None:
            self.busy = self.jobs.busy
            self.status_text = self.jobs.status_text

        self._update_tab_labels()
        self._update_can_install()

    def _update_can_install(self):
        tab = self.selected_tab
        pkg = tab.selected if tab is not None else None
        self.can_install_selected = (
            not self.busy and pkg is not None and not pkg.installed
        )
        self.install_action_label = (
            f"Install {pkg.version}"
            if self.can_install_selected and pkg.version
            else "Install"
        )

    @observe("tabs,tabs:items")
    def _on_tabs_changed(self, event):
        self._update_tab_labels()
        self._update_can_install()

    def _update_tab_labels(self):
        """Set ``tab_label`` on every tab, disambiguating identical names with
        the channel's owner or host."""
        counts = {}

        for tab in self.tabs:
            key = tab.title.lower()
            counts[key] = counts.get(key, 0) + 1

        for tab in self.tabs:
            if not tab.is_public and counts.get(tab.title.lower(), 0) > 1:
                suffix = _tab_disambiguator(tab.channel_url)
                tab.tab_label = f"{tab.title} ({suffix})" if suffix else tab.title
            else:
                tab.tab_label = tab.title

    @observe("jobs")
    def _on_jobs_changed(self, event):
        jobs = event.new
        self.busy = bool(jobs.busy) if jobs is not None else False
        self.status_text = (jobs.status_text or "") if jobs is not None else ""

    @observe("jobs:busy")
    def _on_jobs_busy(self, event):
        self.busy = bool(event.new)
        self._update_can_install()

    @observe("jobs:status_text")
    def _on_jobs_status_text(self, event):
        self.status_text = event.new or ""

    @observe("selected_tab")
    def _on_selected_tab_changed(self, event):
        tab = event.new
        self.selected_tab_signing_in = (
            bool(tab.signing_in) if tab is not None else False
        )
        self._update_can_install()

    @observe(
        "selected_tab:selected,selected_tab:selected:installed,"
        "selected_tab:selected:version,busy"
    )
    def _on_install_eligibility_changed(self, event):
        for tab in self.tabs:
            tab.busy = self.busy

        self._update_can_install()

    @observe("selected_tab:signing_in")
    def _on_selected_tab_signing_in(self, event):
        self.selected_tab_signing_in = bool(event.new)

    def _preferences_default(self):
        return plugin_channels_preferences()

    def _tabs_default(self):
        urls = []
        seen = {normalize_channel_url(PLUGIN_CHANNEL_URL)}

        for url in (*self.preferences.channel_urls, *_installed_plugin_channels()):
            normalized = normalize_channel_url(url)

            if not normalized or normalized in seen:
                continue

            seen.add(normalized)
            urls.append(normalized)

        added = [BrowsePluginsModel(channel_url=url, removable=True) for url in urls]

        return [BrowsePluginsModel(), *added]

    def channel_in_use(self, channel_url):
        """True when at least one installed plugin came from ``channel_url``."""
        return normalize_channel_url(channel_url) in _installed_plugin_channels()

    def _selected_tab_default(self):
        return self.tabs[0]

    def select_channel(self, channel_url):
        """Select the existing tab matching ``channel_url``, if present."""
        target = normalize_channel_url(channel_url)

        for tab in self.tabs:
            if normalize_channel_url(tab.channel_url) == target:
                self.selected_tab = tab

                return tab

        return None

    def add_channel(self, url):
        """Add a tab for ``url``, save it and show it; return the tab.
        Raises ValueError when ``url`` is not a channel URL or is already
        listed."""
        channel_url = validate_channel_url(url, self._added_channel_urls())
        tab = BrowsePluginsModel(channel_url=channel_url, removable=True)

        self.tabs.append(tab)
        self._save()
        self.selected_tab = tab

        return tab

    def remove_channel(self, tab, *, remove_from_manifest=True):
        """Forget an added channel: drop its tab and saved URL, and remove its
        cached list unless the workspace manifest still lists the channel —
        uninstalling its last plugin drops it from the manifest and deletes
        the cache then. Plugins installed from it stay installed. The public
        tab stays."""
        if not tab.removable or tab not in self.tabs:
            return

        self.tabs.remove(tab)
        self._save()
        self.selected_tab = self.tabs[0]

        if remove_from_manifest:
            package_installer.remove_unused_added_channels(
                preferences=self._fresh_preferences()
            )
            self._drop_channel_cache_unless_in_manifest(tab.channel_url)

    def _drop_channel_cache_unless_in_manifest(self, channel_url):
        """Delete ``channel_url``'s cached list when the workspace manifest no
        longer lists the channel. An unreadable manifest keeps the cache."""
        try:
            listed = external_plugins.workspace_channel_urls()
        except InstallError as e:
            logger.warning(f"keeping the cached list of {channel_url}: {e}")

            return

        if normalize_channel_url(channel_url) in listed:
            return

        try:
            channel_index_file(channel_url).unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"could not delete the cached list of {channel_url}: {e}")

    def _added_channel_urls(self):
        return [tab.channel_url for tab in self.tabs if tab.removable]

    def _fresh_preferences(self):
        """Re-read the preferences file so keys written elsewhere stay intact."""
        filename = getattr(
            getattr(self.preferences, "preferences", None), "filename", None
        )

        if filename:
            return plugin_channels_preferences(filename)

        return self.preferences

    def _save(self):
        """Write only the added channel URLs to their file, preserving every
        other persisted key. A read-only or locked file must not break the
        window; the change then holds for this session only."""
        prefs = self._fresh_preferences()
        prefs.channel_urls = self._added_channel_urls()

        try:
            prefs.preferences.flush()
        except OSError as e:
            logger.error(f"Could not save the added plugin channels: {e}")

        self.preferences = prefs
