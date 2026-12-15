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
from traits.api import Any, Bool, Event, HasTraits, Instance, List, Str, observe

# Local imports.
from . import channels, package_installer, plugin_dependencies
from .access_model import lock_tooltip_for_channel
from .browse_model import _DETAILS_CSS, _version_key
from .consts import (
    DEFAULT_CHANNEL_TAB_LABEL,
    INSTALLED_STATE_CURRENT,
    INSTALLED_STATE_OFFLINE,
    INSTALLED_STATE_SIGN_IN_REQUIRED,
    INSTALLED_STATE_UNKNOWN_SOURCE,
    INSTALLED_STATE_UPGRADE_AVAILABLE,
    PLUGIN_CHANNEL_URL,
)
from .errors import ChannelAccessError, InstallError
from .group_manager import PluginGroupManager
from .jobs_model import PluginJobsModel

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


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


def source_display_name(channel_url):
    """Short human-readable source name for ``channel_url``."""
    if not channel_url:
        return "Unknown source"

    normalized = channels.normalize_channel_url(channel_url)

    if normalized == channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
        return DEFAULT_CHANNEL_TAB_LABEL

    return channels.channel_name(normalized) or normalized


#: Human-readable status text per installed-package check state.
_INSTALLED_STATE_LABELS = {
    INSTALLED_STATE_CURRENT: "Up to date",
    INSTALLED_STATE_UPGRADE_AVAILABLE: "Update available",
    INSTALLED_STATE_SIGN_IN_REQUIRED: "Sign-in required to check for updates",
    INSTALLED_STATE_OFFLINE: "Offline — could not check for updates",
    INSTALLED_STATE_UNKNOWN_SOURCE: "Source channel unknown — not checked",
}

_UNCHECKED_STATES = frozenset(
    {
        INSTALLED_STATE_SIGN_IN_REQUIRED,
        INSTALLED_STATE_OFFLINE,
        INSTALLED_STATE_UNKNOWN_SOURCE,
    }
)


class GroupRow(HasTraits):
    """One toggleable plugin group as shown in the dialog."""

    name = Str()
    label = Str()
    enabled = Bool(False)
    locked = Bool(False)
    lock_tooltip = Str()
    channel_url = Str()
    sign_in = Event()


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

    #: Short channel name shown in the Source column.
    source_label = Str()

    #: Per-row update-check state (current, upgrade_available, sign_in_required,
    #: offline, unknown_source).
    check_state = Str(INSTALLED_STATE_CURRENT)

    #: True while a plugin job is active; gates per-row mutations.
    busy = Bool(False)

    #: True when the package's private source channel is currently locked.
    locked = Bool(False)

    #: Tooltip explaining why the package is locked and which channel to sign in to.
    lock_tooltip = Str()

    open_docs = Event()
    upgrade = Event()
    uninstall = Event()
    sign_in = Event()

    def traits_init(self):
        if not self.source_label:
            self.source_label = source_display_name(self.channel_url)

    @observe("channel_url")
    def _sync_source_label(self, event):
        self.source_label = source_display_name(event.new)

    def upgrade_available(self):
        """True when the channel offers a newer version than the installed
        one. ``available_versions`` is newest-first and always contains the
        current version, so a differing head is exactly 'newer exists'. Never
        reports an upgrade when the channel could not be checked."""
        if self.check_state in _UNCHECKED_STATES:
            return False

        return (
            bool(self.available_versions) and self.available_versions[0] != self.version
        )


def format_installed_details_html(row, stylesheet=""):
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
    source_text = esc(row.source_label or source_display_name(row.channel_url))

    if row.channel_url:
        source_text = (
            f"{source_text} <span class='meta'>({esc(row.channel_url)})</span>"
        )

    status_text = _INSTALLED_STATE_LABELS.get(row.check_state, "")

    if row.locked:
        status_text = row.lock_tooltip or lock_tooltip_for_channel(row.channel_url)
    elif row.upgrade_available():
        status_text = f"Update available ({row.available_versions[0]})"

    detail_rows = [
        ("Package", esc(row.dist_name)),
        ("Source", source_text),
        ("Installed version", esc(row.version)),
        ("Status", esc(status_text)),
        ("Available versions", versions),
        ("Documentation", doc),
        ("Plugin groups", groups),
    ]
    row_html = "".join(
        f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in detail_rows
    )
    css_text = stylesheet or _DETAILS_CSS

    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{css_text}</style></head><body>"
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

    #: Live-palette stylesheet injected by the controller for HTML details.
    details_css = Str()

    #: The Envisage application the Apply reconciles against.
    application = Any()

    #: Shared FIFO job queue (plugin-owned in the app, standalone otherwise).
    jobs = Instance(PluginJobsModel)

    #: Mirrored from ``jobs.busy`` so TraitsUI ``enabled_when``/``visible_when`` react.
    busy = Bool(False)

    #: Mirrored from ``jobs.status_text`` for the inline status line.
    status_text = Str()

    #: True while installed packages or channel versions are loading in the background.
    loading_installed = Bool(False)

    #: Inline status line shown in Installed Packages while loading.
    loading_installed_message = Str()

    def _jobs_default(self):
        return PluginJobsModel()

    def traits_init(self):
        if self.jobs is not None:
            self.busy = self.jobs.busy
            self.status_text = self.jobs.status_text

    @observe("jobs")
    def _on_jobs_changed(self, event):
        jobs = event.new
        self.busy = bool(jobs.busy) if jobs is not None else False
        self.status_text = (jobs.status_text or "") if jobs is not None else ""

    @observe("jobs:busy")
    def _on_jobs_busy(self, event):
        self.busy = bool(event.new)

    @observe("jobs:status_text")
    def _on_jobs_status_text(self, event):
        self.status_text = event.new or ""

    @observe("busy")
    def _sync_installed_rows_busy(self, event):
        for row in self.installed_rows:
            row.busy = self.busy

    @observe("installed_selected,details_css")
    def _update_installed_details(self, event):
        """Fill the details pane for the selected installed package (blank when
        nothing is selected)."""
        self.installed_details_text = (
            format_installed_details_html(
                self.installed_selected, stylesheet=self.details_css
            )
            if self.installed_selected
            else ""
        )

    def _rows_default(self):
        return self._build_rows()

    def refresh(self):
        self.rows = self._build_rows()

    def refresh_installed(self):
        """Synchronous helper (tests / standalone): read installed package
        metadata and rebuild ``installed_rows``."""
        self.apply_installed_rows_data(
            self.fetch_installed_rows_data(self.installed_plugins())
        )

    def apply_installed_rows_data(self, row_specs):
        """GUI thread: rebuild ``installed_rows`` from worker-collected specs,
        re-selecting the same package by name so the details pane follows."""
        keep = self.installed_selected.dist_name if self.installed_selected else ""
        self.installed_rows = [
            InstalledPackageRow(**spec, busy=self.busy) for spec in row_specs
        ]
        self.installed_selected = next(
            (r for r in self.installed_rows if r.dist_name == keep), None
        )

    def _build_rows(self):
        gate = getattr(self.manager, "access_gate", None)
        rows = []

        for group in self.manager.groups.values():
            authorized = (
                self.manager.is_group_authorized(group.name)
                if hasattr(self.manager, "is_group_authorized")
                else True
            )
            channel_url = ""
            tooltip = ""

            if not authorized:
                reason = (
                    self.manager.group_lock_reason(group.name)
                    if hasattr(self.manager, "group_lock_reason")
                    else ""
                )

                if gate is not None and group.dist_name:
                    channel_url = gate.distribution_status(group.dist_name).get(
                        "channel_url", ""
                    )

                tooltip = lock_tooltip_for_channel(channel_url, reason)

            rows.append(
                GroupRow(
                    name=group.name,
                    label=group.label or group.name,
                    enabled=self.manager.persisted_enabled(group.name),
                    locked=not authorized,
                    lock_tooltip=tooltip,
                    channel_url=channel_url,
                )
            )

        return rows

    def refresh_lock_states(self):
        """Update only lock state and tooltips on existing rows without
        rebuilding rows or discarding unapplied checkbox edits."""
        gate = getattr(self.manager, "access_gate", None)

        for row in self.rows:
            group = self.manager.groups.get(row.name)

            if group is None:
                continue

            authorized = (
                self.manager.is_group_authorized(group.name)
                if hasattr(self.manager, "is_group_authorized")
                else True
            )
            channel_url = ""
            tooltip = ""

            if not authorized:
                reason = (
                    self.manager.group_lock_reason(group.name)
                    if hasattr(self.manager, "group_lock_reason")
                    else ""
                )

                if gate is not None and group.dist_name:
                    channel_url = gate.distribution_status(group.dist_name).get(
                        "channel_url", ""
                    )

                tooltip = lock_tooltip_for_channel(channel_url, reason)

            row.locked = not authorized
            row.channel_url = channel_url
            row.lock_tooltip = tooltip

        if gate is not None:
            for row in self.installed_rows:
                decision = gate.distribution_status(row.dist_name)
                locked = not decision["authorized"]
                row.locked = locked
                row.lock_tooltip = (
                    lock_tooltip_for_channel(
                        row.channel_url or decision.get("channel_url", ""),
                        decision.get("reason", ""),
                    )
                    if locked
                    else ""
                )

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

    def _installed_channels(self):
        """Return {normalized_name: normalized channel URL} of installed
        packages from conda-meta, or None when conda-meta cannot be read
        (logging a warning instead of silently assuming the public channel)."""
        try:
            installed = package_installer.installed_package_channels()
        except InstallError as e:
            logger.warning(f"could not read installed package channels: {e}")

            return None

        return {
            package_installer.normalize_package_name(name): (
                channels.normalize_channel_url(url)
            )
            for name, url in installed.items()
        }

    def fetch_installed_rows_data(self, installed_plugins):
        """Worker-thread safe (no trait mutation): gather row specs for
        ``installed_plugins`` by reading ``conda-meta``, ``dist-info``,
        per-channel caches, and documentation URLs."""
        dists = package_installer.installed_plugin_dists()
        installed_channels = self._installed_channels()
        public = channels.normalize_channel_url(PLUGIN_CHANNEL_URL)
        cache_by_channel = {}
        row_specs = []

        for manifest_name, label, dist_name, group_names in installed_plugins:
            current = dists.get(dist_name, "")
            norm_name = package_installer.normalize_package_name(dist_name)

            if installed_channels is None:
                channel_url = ""
            else:
                channel_url = installed_channels.get(norm_name, public)

            cache_url = channel_url or public

            if cache_url not in cache_by_channel:
                cache_by_channel[cache_url] = package_installer.read_cached_index(
                    cache_url
                )

            avail = _available_versions(dist_name, cache_by_channel[cache_url], current)

            if not channel_url:
                check_state = INSTALLED_STATE_UNKNOWN_SOURCE
            elif bool(avail) and avail[0] != current:
                check_state = INSTALLED_STATE_UPGRADE_AVAILABLE
            else:
                check_state = INSTALLED_STATE_CURRENT

            gate = getattr(self.manager, "access_gate", None)
            locked = False
            lock_tooltip = ""

            if gate is not None:
                decision = gate.distribution_status(dist_name)
                locked = not decision["authorized"]

                if locked:
                    lock_tooltip = lock_tooltip_for_channel(
                        channel_url or decision.get("channel_url", ""),
                        decision.get("reason", ""),
                    )

            row_specs.append(
                {
                    "name": dist_name,
                    "dist_name": dist_name,
                    "label": label,
                    "manifest_name": manifest_name,
                    "group_names": list(group_names),
                    "version": current,
                    "available_versions": avail,
                    "channel_url": channel_url,
                    "source_label": source_display_name(channel_url),
                    "check_state": check_state,
                    "doc_url": package_installer.documentation_url(dist_name),
                    "locked": locked,
                    "lock_tooltip": lock_tooltip,
                }
            )

        return row_specs

    def apply_channel_data(self, by_channel, channel_states=None):
        """GUI-thread: refresh each row's available versions and check state
        from freshly fetched per-channel data."""
        public = channels.normalize_channel_url(PLUGIN_CHANNEL_URL)
        states = channel_states or {}

        for row in self.installed_rows:
            packages = by_channel.get(row.channel_url or public, ())
            row.available_versions = _available_versions(
                row.dist_name, packages, row.version
            )

            if not row.channel_url:
                row.check_state = INSTALLED_STATE_UNKNOWN_SOURCE
            elif row.channel_url in states:
                row.check_state = states[row.channel_url]
            elif (
                bool(row.available_versions)
                and row.available_versions[0] != row.version
            ):
                row.check_state = INSTALLED_STATE_UPGRADE_AVAILABLE
            else:
                row.check_state = INSTALLED_STATE_CURRENT

        self._update_installed_details(None)

    # --- worker-thread safe ops (no trait mutation) ---
    def do_install_version(self, dist_name, version, channel_url=None):
        """Replace a package with a specific version (version dropdown select)."""
        return package_installer.reinstall_from_channel(
            dist_name, channel_url, version=version
        )

    def do_upgrade(self, dist_name, channel_url=None):
        """Upgrade a package to the latest channel version (upgrade button)."""
        return package_installer.upgrade_package(dist_name, channel_url)

    def do_search_channel_with_status(self):
        """Re-fetch every channel's package list, returning
        ``(by_channel, channel_states)`` where ``channel_states`` maps failed
        added channels to ``sign_in_required`` or ``offline``."""
        public, *added = package_installer.known_channel_urls()
        by_channel = {public: list(package_installer.search_channel(public))}
        channel_states = {}

        for channel_url in added:
            try:
                by_channel[channel_url] = list(
                    package_installer.search_channel(channel_url)
                )

            except ChannelAccessError as e:
                logger.warning(
                    f"could not refresh {channel_url} (sign-in required), "
                    f"using cache: {e}"
                )
                by_channel[channel_url] = package_installer.read_cached_index(
                    channel_url
                )
                channel_states[channel_url] = INSTALLED_STATE_SIGN_IN_REQUIRED

            except (InstallError, OSError) as e:
                logger.warning(f"could not refresh {channel_url}, using its cache: {e}")
                by_channel[channel_url] = package_installer.read_cached_index(
                    channel_url
                )
                channel_states[channel_url] = INSTALLED_STATE_OFFLINE

        return by_channel, channel_states

    def do_search_channel(self):
        """Re-fetch every channel's package list (Refresh Versions). Returns
        ``{channel_url: packages}``; the controller applies it on the GUI
        thread. The public channel's failure raises as before; an added
        channel that cannot be listed contributes its cached list instead."""
        by_channel, _states = self.do_search_channel_with_status()

        return by_channel

    def removable_plugin_dependencies(self, dist_name):
        """Plugin packages pixi would remove alongside ``dist_name``."""
        return plugin_dependencies.removable_plugin_dependencies(
            dist_name, package_installer.installed_plugin_dists()
        )

    def do_uninstall(self, dist_name, keep=None):
        """Worker-thread safe: remove the package (no trait mutation)."""
        return package_installer.uninstall_package(dist_name, keep=keep)
