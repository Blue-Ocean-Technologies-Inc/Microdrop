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

# Enthought library imports.
from traits.api import Any, Bool, HasTraits, Instance, List, Str, observe

# Microdrop utils imports.
from microdrop_utils.plugin_access_decisions import (
    LOCK_DEPENDENCY,
    LOCK_SIGN_IN,
    decision_lock_kind,
)

# Local imports.
from . import channels, package_installer, plugin_dependencies
from .access_model import lock_tooltip_for_channel
from .consts import (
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
from .manage_rows import (
    GroupRow,
    InstalledPackageRow,
    _available_versions,
    format_installed_details_html,
    source_display_name,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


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

    def _group_lock_state(self, group):
        """Return the lock traits of ``group``'s row: ``locked``,
        ``lock_kind``, ``lock_tooltip`` and ``channel_url``."""
        authorized = (
            self.manager.is_group_authorized(group.name)
            if hasattr(self.manager, "is_group_authorized")
            else True
        )

        if authorized:
            return {
                "locked": False,
                "lock_kind": LOCK_SIGN_IN,
                "lock_tooltip": "",
                "channel_url": "",
            }

        gate = getattr(self.manager, "access_gate", None)
        reason = (
            self.manager.group_lock_reason(group.name)
            if hasattr(self.manager, "group_lock_reason")
            else ""
        )
        decision = (
            gate.distribution_status(group.dist_name)
            if gate is not None and group.dist_name
            else {}
        )
        channel_url = decision.get("channel_url", "")

        # An authorised group is locked only by a locked plugin it requires.
        kind = (
            LOCK_DEPENDENCY
            if decision.get("authorized")
            else decision_lock_kind(decision)
        )

        return {
            "locked": True,
            "lock_kind": kind,
            "lock_tooltip": lock_tooltip_for_channel(channel_url, reason, kind),
            "channel_url": channel_url,
        }

    def _build_rows(self):
        rows = []

        for group in self.manager.groups.values():
            saved = self.manager.persisted_enabled(group.name)
            rows.append(
                GroupRow(
                    name=group.name,
                    label=group.label or group.name,
                    enabled=saved,
                    saved_enabled=saved,
                    **self._group_lock_state(group),
                )
            )

        return rows

    def refresh_lock_states(self):
        """Update only lock state and tooltips on existing rows without
        rebuilding them. Unapplied checkbox edits survive, except on a group
        that just locked: its saved choice is frozen, so the edit is dropped
        rather than applied after unlock."""
        gate = getattr(self.manager, "access_gate", None)

        for row in self.rows:
            group = self.manager.groups.get(row.name)

            if group is None:
                continue

            lock_state = self._group_lock_state(group)
            saved = self.manager.persisted_enabled(group.name)

            if lock_state["locked"] and not row.locked:
                row.enabled = saved

            row.trait_set(saved_enabled=saved, **lock_state)

        if gate is not None:
            for row in self.installed_rows:
                row.trait_set(
                    **self._installed_lock_state(gate, row.dist_name, row.channel_url)
                )

    @staticmethod
    def _installed_lock_state(gate, dist_name, channel_url):
        """Return the lock traits of ``dist_name``'s installed-package row."""
        decision = gate.distribution_status(dist_name) if gate is not None else {}

        if not decision or decision["authorized"]:
            return {"locked": False, "lock_kind": LOCK_SIGN_IN, "lock_tooltip": ""}

        kind = decision_lock_kind(decision)
        tooltip = lock_tooltip_for_channel(
            channel_url or decision.get("channel_url", ""),
            decision.get("reason", ""),
            kind,
        )

        return {"locked": True, "lock_kind": kind, "lock_tooltip": tooltip}

    def desired(self):
        """{group_name: enabled} from the current checkbox states; locked rows
        are left out, their saved choice being frozen until access returns."""
        return {row.name: row.enabled for row in self.rows if not row.locked}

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
                    **self._installed_lock_state(gate, dist_name, channel_url),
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
