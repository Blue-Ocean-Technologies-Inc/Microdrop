# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free model for the Manage Plugins window.

One row per plugin group (with its enable state) plus the enable/uninstall
operations the controller invokes. No Qt, no dialogs, no threading — the
controller (a Handler) owns those.
"""

# Standard library imports.
import html

# Enthought library imports.
from traits.api import Any, Bool, Dict, Event, HasTraits, Instance, List, Str, observe

# Local imports.
from . import channels, package_installer, plugin_dependencies
from .browse_model import _DETAILS_CSS, _version_key
from .consts import PLUGIN_CHANNEL_URL
from .group_manager import PluginGroupManager

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Session cache of {normalized_package_name: normalized_channel_url},
#: populated on a worker thread so opening/refreshing Manage Plugins never
#: blocks the GUI thread on `pixi list --json`. None until loaded.
_installed_channels_cache = None


def cached_installed_channels():
    """A copy of the session cache of installed package channels, or None
    before it has been loaded."""
    if _installed_channels_cache is None:
        return None

    return dict(_installed_channels_cache)


def _available_versions(dist_name, channel, current=""):
    """Versions of ``dist_name`` present in the cached ``channel`` package list,
    newest first. Always includes the currently-installed ``current`` version
    so the dropdown can preselect it even when the channel cache is stale or
    missing that build."""
    target = package_installer.normalize_package_name(dist_name)
    versions = {
        str(pkg.get("version", ""))
        for pkg in channel
        if pkg.get("name")
        and package_installer.normalize_package_name(pkg["name"]) == target
        and pkg.get("version")
    }

    if current:
        versions.add(current)

    return sorted((v for v in versions if v), key=_version_key, reverse=True)


class GroupRow(HasTraits):
    """One toggleable plugin group as shown in the dialog."""

    name = Str()
    label = Str()
    enabled = Bool(False)


class InstalledPackageRow(HasTraits):
    """One installed plugin *package* in the Installed Packages table.

    ``version`` is the current/selected version — the controller observes it
    and installs the chosen build. The three Events are fired by the table's
    glyph columns; the controller observes them to open docs / upgrade /
    uninstall. Qt-free."""

    name = Str()  # package (distribution) name, shown in the table
    dist_name = Str()  # join key for versions + docs (== name here)
    label = Str()  # friendly manifest label, used in dialogs
    manifest_name = Str()
    group_names = List(Str)

    version = Str()  # current / selected version
    available_versions = List(Str)  # dropdown choices, newest first
    channel_url = Str(PLUGIN_CHANNEL_URL)  # channel the package came from
    doc_url = Str()  # repo/docs URL, "" until the plugin re-releases

    open_docs = Event()
    upgrade = Event()
    uninstall = Event()

    def upgrade_available(self):
        """True when the channel offers a newer version than the installed
        one. ``available_versions`` is newest-first and always contains the
        current version, so a differing head is exactly 'newer exists'."""
        return (
            bool(self.available_versions) and self.available_versions[0] != self.version
        )


def format_installed_details_html(row):
    """Styled HTML details for an installed package (shown in the details pane).
    The documentation URL is a real ``<a href>`` the HTMLEditor opens in the
    system browser; every value is HTML-escaped. Reuses the browse panel's CSS
    so both details views look the same in light/dark."""

    def esc(value):
        return html.escape(str(value if value is not None else ""))

    doc = (
        f'<a href="{esc(row.doc_url)}">{esc(row.doc_url)}</a>'
        if row.doc_url
        else "<i>Available after the plugin's next release.</i>"
    )
    versions = ", ".join(esc(v) for v in row.available_versions) or esc(row.version)
    groups = ", ".join(esc(g) for g in row.group_names) or "—"
    detail_rows = [
        ("Package", esc(row.dist_name)),
        ("Installed version", esc(row.version)),
        ("Available versions", versions),
        ("Documentation", doc),
        ("Plugin groups", groups),
    ]
    row_html = "".join(
        f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in detail_rows
    )
    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{_DETAILS_CSS}</style></head><body>"
        f"<h2>{esc(row.label or row.dist_name)}</h2><table>{row_html}</table>"
        f"</body></html>"
    )


class ManagePluginsModel(HasTraits):
    """Rows snapshotting the manager's groups + the operations the controller
    invokes; ``desired()`` reads the edited checkboxes back as the reconcile
    target."""

    manager = Instance(PluginGroupManager)
    rows = List(Instance(GroupRow))
    installed_rows = List(Instance(InstalledPackageRow))

    #: Row selected in the Installed Packages table + its details-pane HTML.
    installed_selected = Instance(InstalledPackageRow)
    installed_details_text = Str()

    #: The Envisage application the Apply reconciles against.
    application = Any()

    #: {normalized_name: normalized_channel_url} loaded off the GUI thread.
    _installed_channels = Dict(Str, Str)

    def __installed_channels_default(self):
        return dict(_installed_channels_cache) if _installed_channels_cache else {}

    def has_installed_channels_cache(self):
        """True once installed package channels have been loaded this session."""
        return _installed_channels_cache is not None

    @observe("installed_selected")
    def _update_installed_details(self, event):
        """Fill the details pane for the selected installed package (blank when
        nothing is selected)."""
        self.installed_details_text = (
            format_installed_details_html(self.installed_selected)
            if self.installed_selected
            else ""
        )

    def _rows_default(self):
        return self._build_rows()

    def _installed_rows_default(self):
        return self._build_installed_rows()

    def refresh(self):
        self.rows = self._build_rows()

    def refresh_installed(self):
        """Rebuild the Installed Packages rows, re-selecting the same package
        by name. The rows are FRESH objects — keeping the old selection object
        would leave the details pane rendering the previous version's
        metadata after a version change. Re-assigning the selection fires
        ``_update_installed_details``, so the pane follows; a package that
        vanished (uninstall) clears the selection and blanks the pane."""
        keep = self.installed_selected.dist_name if self.installed_selected else ""
        self.installed_rows = self._build_installed_rows()
        self.installed_selected = next(
            (r for r in self.installed_rows if r.dist_name == keep), None
        )

    def _build_rows(self):
        return [
            GroupRow(
                name=group.name, label=group.label or group.name, enabled=group.loaded
            )
            for group in self.manager.groups.values()
        ]

    def desired(self):
        """{group_name: enabled} from the current checkbox states."""
        return {row.name: row.enabled for row in self.rows}

    def apply(self):
        """Commit enable/disable as a live hot-load (no relaunch)."""
        self.manager.apply(self.application, self.desired())

    def installed_plugins(self):
        """[(manifest_name, label, dist_name, [group_names])] — the
        uninstallable (non-bundled) plugins."""
        return self.manager.installed_plugins()

    def fetch_installed_channels(self):
        """Worker-thread safe: return {normalized_name: normalized channel URL}
        of installed packages, or None when pixi cannot tell (logging a
        warning instead of silently assuming the public channel)."""
        try:
            installed = package_installer.installed_package_channels()
        except package_installer.InstallError as e:
            logger.warning(f"could not read installed package channels: {e}")

            return None

        return {
            package_installer.normalize_package_name(name): (
                channels.normalize_channel_url(url)
            )
            for name, url in installed.items()
        }

    def apply_installed_channels(self, installed_channels):
        """GUI-thread: apply worker-fetched installed package channels,
        updating the session cache and rebuilding rows. None means the lookup
        failed — keep existing state instead of assuming the public channel."""
        global _installed_channels_cache

        if installed_channels is None:
            return

        _installed_channels_cache = dict(installed_channels)
        self._installed_channels = dict(installed_channels)
        self.refresh_installed()

    def _build_installed_rows(self):
        """One row per installed plugin package, joining the manager's
        installed-plugin list with each dist's current version
        (``installed_plugin_dists``), available versions from its own channel's
        cache, and documentation URL (``documentation_url``). Never invokes
        pixi on the GUI thread."""
        dists = package_installer.installed_plugin_dists()
        installed_channels = self._installed_channels
        channels_known = _installed_channels_cache is not None or bool(
            installed_channels
        )
        public = channels.normalize_channel_url(PLUGIN_CHANNEL_URL)
        cache_by_channel = {}
        rows = []

        for manifest_name, label, dist_name, group_names in self.installed_plugins():
            current = dists.get(dist_name, "")
            norm_name = package_installer.normalize_package_name(dist_name)
            channel_url = installed_channels.get(
                norm_name, public if channels_known else ""
            )
            cache_url = channel_url or public

            if cache_url not in cache_by_channel:
                cache_by_channel[cache_url] = package_installer.read_cached_index(
                    cache_url
                )

            rows.append(
                InstalledPackageRow(
                    name=dist_name,
                    dist_name=dist_name,
                    label=label,
                    manifest_name=manifest_name,
                    group_names=list(group_names),
                    version=current,
                    available_versions=_available_versions(
                        dist_name, cache_by_channel[cache_url], current
                    ),
                    channel_url=channel_url,
                    doc_url=package_installer.documentation_url(dist_name),
                )
            )

        return rows

    def apply_channel_data(self, by_channel):
        """GUI-thread: refresh each row's available versions from freshly
        fetched per-channel data (the result of ``do_search_channel``)."""
        public = channels.normalize_channel_url(PLUGIN_CHANNEL_URL)

        for row in self.installed_rows:
            packages = by_channel.get(row.channel_url or public, ())
            row.available_versions = _available_versions(
                row.dist_name, packages, row.version
            )

    # --- worker-thread safe ops (no trait mutation) ---
    def do_install_version(self, dist_name, version, channel_url=None):
        """Replace a package with a specific version (version dropdown select)."""
        return package_installer.reinstall_from_channel(
            dist_name, channel_url, version=version
        )

    def do_upgrade(self, dist_name, channel_url=None):
        """Upgrade a package to the latest channel version (upgrade button)."""
        return package_installer.upgrade_package(dist_name, channel_url)

    def do_search_channel(self):
        """Re-fetch every channel's package list (Refresh Versions). Returns
        ``{channel_url: packages}``; the controller applies it on the GUI
        thread. The public channel's failure raises as before; an added
        channel that cannot be listed contributes its cached list instead."""
        public, *added = package_installer.known_channel_urls()
        by_channel = {public: list(package_installer.search_channel(public))}

        for channel_url in added:
            try:
                by_channel[channel_url] = list(
                    package_installer.search_channel(channel_url)
                )

            except package_installer.InstallError as e:
                logger.warning(f"could not refresh {channel_url}, using its cache: {e}")
                by_channel[channel_url] = package_installer.read_cached_index(
                    channel_url
                )

        return by_channel

    def removable_plugin_dependencies(self, dist_name):
        """Plugin packages pixi would remove alongside ``dist_name``."""
        return plugin_dependencies.removable_plugin_dependencies(
            dist_name, package_installer.installed_plugin_dists()
        )

    def do_uninstall(self, dist_name, keep=None):
        """Worker-thread safe: remove the package (no trait mutation)."""
        return package_installer.uninstall_package(dist_name, keep=keep)
