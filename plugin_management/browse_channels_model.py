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

# Enthought library imports.
from traits.api import HasTraits, Instance, List, Str

# Local imports.
from . import manage_model, package_installer
from .browse_model import BrowsePluginsModel
from .channels import (
    PluginChannelsPreferences,
    channel_index_file,
    normalize_channel_url,
    plugin_channels_preferences,
    validate_channel_url,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ChannelUrlEntry(HasTraits):
    """What the Add Channel dialog edits."""

    #: The channel URL as typed; ``BrowseChannelsModel.add_channel`` checks it.
    url = Str()


class BrowseChannelsModel(HasTraits):
    """The Browse Plugins tabs, and adding/removing channels."""

    #: The saved list of added channel URLs.
    preferences = Instance(PluginChannelsPreferences)

    #: One tab per channel: the public one first, then the added ones.
    tabs = List(Instance(BrowsePluginsModel))

    #: The tab shown; Install and Refresh act on it.
    selected_tab = Instance(BrowsePluginsModel)

    def _preferences_default(self):
        return plugin_channels_preferences()

    def _tabs_default(self):
        added = [
            BrowsePluginsModel(channel_url=url, removable=True)
            for url in self.preferences.channel_urls
        ]

        return [BrowsePluginsModel(), *added]

    def _selected_tab_default(self):
        return self.tabs[0]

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

    def remove_channel(self, tab):
        """Forget an added channel: drop its tab and saved URL, and remove its
        cached list unless an installed plugin still comes from it. Plugins
        installed from it stay installed. The public tab stays.

        Never runs ``pixi list`` on the GUI thread: uses the session channel
        cache when available and returns True when cache cleanup is settled,
        or False when the caller must fetch installed channels off-thread and
        pass them to :meth:`drop_channel_cache_if_unused`."""

        if not tab.removable or tab not in self.tabs:
            return True

        self.tabs.remove(tab)
        self._save()
        self.selected_tab = self.tabs[0]

        return self.drop_channel_cache_if_unused(
            tab.channel_url, manage_model.cached_installed_channels()
        )

    def fetch_installed_channels(self):
        """Worker-thread safe: return {name: channel URL} from pixi, or None
        when pixi cannot tell."""
        try:
            return package_installer.installed_package_channels()
        except package_installer.InstallError as e:
            logger.warning(
                f"could not check installed plugin channels before dropping cache: {e}"
            )

            return None

    def drop_channel_cache_if_unused(self, channel_url, installed_channels):
        """Delete ``channel_url``'s cached list unless an installed plugin
        still comes from it. Returns False when ``installed_channels`` is None
        and installed plugins exist, meaning the check could not be settled."""
        plugin_names = {
            package_installer.normalize_package_name(name)
            for name in package_installer.installed_plugin_dists()
        }

        if plugin_names:
            if installed_channels is None:
                return False

            target = normalize_channel_url(channel_url)

            if any(
                normalize_channel_url(url) == target
                for name, url in installed_channels.items()
                if package_installer.normalize_package_name(name) in plugin_names
            ):
                return True

        try:
            channel_index_file(channel_url).unlink(missing_ok=True)
        except OSError as e:
            logger.warning(f"could not delete the cached list of {channel_url}: {e}")

        return True

    def _added_channel_urls(self):
        return [tab.channel_url for tab in self.tabs if tab.removable]

    def _save(self):
        """Write the added channel URLs to their file now. A read-only or
        locked file must not break the window; the change then holds for
        this session only."""
        self.preferences.channel_urls = self._added_channel_urls()

        try:
            self.preferences.preferences.flush()
        except OSError as e:
            logger.error(f"Could not save the added plugin channels: {e}")
