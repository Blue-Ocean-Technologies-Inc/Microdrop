# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Model for the launch update-check dialog: the diff between each channel's
fresh list, the previous launch's cached copy, and the installed set —
plus the worker-safe bulk update.

Qt-free (project MVC rule): nothing here imports Qt/pyface or mutates
traits off the GUI thread; ``do_update_all`` only returns data.
"""

# Standard library imports.
import html

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Dict,
    HasTraits,
    Instance,
    List,
    Str,
    Tuple,
    observe,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_LOCK, ICON_SYNC_PROBLEM

# Local imports.
from . import package_installer
from .browse_details import DEFAULT_DETAILS_CSS
from .browse_model import _version_key
from .channels import channel_name, normalize_channel_url
from .consts import DEFAULT_CHANNEL_TAB_LABEL, PLUGIN_CHANNEL_URL
from .env_snapshot import EnvDiff
from .errors import ChannelAccessError, InstallError
from .jobs_model import PluginJobsModel
from .plugin_dependencies import normalize_package_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Hint appended under the new-plugins list (install path lives elsewhere).
NEW_PLUGINS_HINT = (
    "<br><i>Install new plugins via Tools &gt; Manage Plugins &gt; Browse Plugins…</i>"
)


def format_update_button_label(count):
    """Primary action label for the Plugin Updates dialog."""
    if count == 1:
        return "Update 1 plugin"

    if count > 1:
        return f"Update {count} plugins"

    return "Update plugins"


def _channel_label(channel_url):
    """Short channel label for an update row."""
    if not channel_url:
        return DEFAULT_CHANNEL_TAB_LABEL

    normalized = normalize_channel_url(channel_url)

    if normalized == normalize_channel_url(PLUGIN_CHANNEL_URL):
        return DEFAULT_CHANNEL_TAB_LABEL

    return channel_name(normalized) or normalized


class FailedChannelRow(HasTraits):
    """One channel the update check could not list, with an optional Sign in
    recovery action when authentication failed."""

    channel_name = Str()
    channel_url = Str()
    access_refused = Bool(False)
    status_glyph = Str()
    message = Str()
    sign_in = Button("Sign in")


def _latest_by_name(packages) -> dict:
    """Collapse a raw channel package list to {name: latest version str}."""
    latest = {}
    for pkg in packages:
        name = pkg.get("name")
        if not name:
            continue
        version = str(pkg.get("version", ""))
        if name not in latest or _version_key(version) > _version_key(latest[name]):
            latest[name] = version
    return latest


class UpdateReport(HasTraits):
    """What the launch check found. ``updates`` rows are
    (name, installed_version, latest_version); ``new_plugins`` rows are
    (name, latest_version); ``update_channels`` maps each updated package name
    to the channel URL it came from; ``failed_channels`` holds
    (channel_name, access_refused) for channels whose listing failed."""

    updates = List(Tuple(Str, Str, Str))
    new_plugins = List(Tuple(Str, Str))
    update_channels = Dict(Str, Str)

    #: Channels the update check could not list: ``(name, access_refused)``.
    failed_channels = List(Tuple(Str, Bool))

    #: Optional map of failed channel name -> normalized channel URL.
    failed_channel_urls = Dict(Str, Str)

    @property
    def has_content(self):
        return bool(self.updates or self.new_plugins or self.failed_channels)


def compute_update_report(old, new, installed) -> UpdateReport:
    """Diff the fresh channel list against the installed set and the
    previous launch's cached copy.

    - update: installed package whose channel latest is newer than the
      installed version.
    - new plugin: channel package neither installed nor present in the OLD
      cached list. With no old cache (first launch) new-plugin detection
      is skipped entirely — the fetch just wrote the baseline — so a fresh
      install doesn't report every package as "new".
    """
    new_latest = _latest_by_name(new)
    old_names = {
        package_installer.normalize_package_name(name) for name in _latest_by_name(old)
    }
    installed_by_norm = {
        package_installer.normalize_package_name(name): version
        for name, version in installed.items()
    }
    updates = [
        (name, installed_by_norm[norm], latest)
        for name, latest in sorted(new_latest.items())
        if (norm := package_installer.normalize_package_name(name)) in installed_by_norm
        and _version_key(latest) > _version_key(installed_by_norm[norm])
    ]
    new_plugins = []

    if old_names:  # first launch: baseline only
        new_plugins = [
            (name, latest)
            for name, latest in sorted(new_latest.items())
            if (norm := package_installer.normalize_package_name(name))
            not in installed_by_norm
            and norm not in old_names
        ]

    return UpdateReport(updates=updates, new_plugins=new_plugins)


def compute_channels_update_report(
    channel_lists, installed, installed_channels, failed_channels=()
):
    """Merge :func:`compute_update_report` over several channels.

    ``channel_lists`` holds ``(channel URL, old list, new list)`` with the
    public channel first; ``installed_channels`` maps a package name to the
    channel it was installed from (``installed_package_channels``). Each
    installed plugin is checked against its own channel only — one whose
    channel is unknown against the public channel — so a newer build of the
    same name elsewhere is never offered as its update. Only the public
    channel announces new plugins; a plugin installed from any channel is
    never new."""
    public_url = channel_lists[0][0]
    normalized_channels = {
        package_installer.normalize_package_name(name): url
        for name, url in installed_channels.items()
    }
    installed_normalized = {
        package_installer.normalize_package_name(name) for name in installed
    }
    updates, new_plugins = [], []
    update_channels = {}

    for channel_url, old, new in channel_lists:
        own = {
            name: version
            for name, version in installed.items()
            if normalized_channels.get(
                package_installer.normalize_package_name(name), public_url
            )
            == channel_url
        }
        report = compute_update_report(old, new, own)
        updates.extend(report.updates)

        for name, _installed, _latest in report.updates:
            update_channels[name] = channel_url

        if channel_url == public_url:
            new_plugins = [
                (name, version)
                for name, version in report.new_plugins
                if package_installer.normalize_package_name(name)
                not in installed_normalized
            ]

    in_use_channels = {
        normalize_channel_url(normalized_channels[norm])
        for norm in installed_normalized
        if norm in normalized_channels
    }
    relevant_failed = []
    relevant_failed_urls = {}

    for channel_url, access_refused in failed_channels:
        normalized = normalize_channel_url(channel_url)

        if normalized in in_use_channels:
            name = channel_name(channel_url)
            relevant_failed.append((name, access_refused))
            relevant_failed_urls[name] = normalized
        else:
            logger.info(
                f"plugin update check: ignoring failed channel {channel_url} "
                f"(no installed plugins from it)"
            )

    return UpdateReport(
        updates=sorted(updates),
        new_plugins=sorted(new_plugins),
        update_channels=update_channels,
        failed_channels=relevant_failed,
        failed_channel_urls=relevant_failed_urls,
    )


def fetch_added_channel_lists(channel_urls):
    """Worker thread: ``(channel_lists, failed_channels)`` for ``channel_urls``.

    ``channel_lists`` holds ``(channel URL, old list, new list)`` for each
    channel that succeeded (reading its cache before the fetch rewrites it);
    ``failed_channels`` holds ``(channel_url, access_refused)`` for every
    channel whose listing failed so channels with installed plugins are not
    silently treated as up to date.
    """
    channel_lists = []
    failed_channels = []

    for channel_url in channel_urls:
        old = package_installer.read_cached_index(channel_url)

        try:
            new = package_installer.search_channel(channel_url)

        except ChannelAccessError as e:
            logger.warning(
                f"plugin update check: {channel_url} refused access (HTTP {e.status})"
            )
            failed_channels.append((channel_url, True))
            continue

        except (InstallError, OSError) as e:
            logger.warning(f"plugin update check could not list {channel_url}: {e}")
            failed_channels.append((channel_url, False))
            continue

        channel_lists.append((channel_url, old, new))

    return channel_lists, failed_channels


def installed_plugin_channels():
    """Worker thread: the channel each installed package came from, or {}
    when pixi cannot tell — every plugin is then checked against the public
    channel, as before channels could be added."""
    try:
        return package_installer.installed_package_channels()

    except InstallError as e:
        logger.warning(f"could not tell which channel each plugin came from: {e}")

        return {}


class UpdateDialogModel(HasTraits):
    """Rows shown by the update dialog + the worker-safe bulk update."""

    report = Instance(UpdateReport)

    #: Summary heading above the updates list (e.g. '2 updates available').
    updates_heading = Str()

    updates_html = Str()
    new_plugins_html = Str()

    #: HTML lines reporting added channels the update check could not list.
    failed_channels_html = Str()

    #: Per-channel rows for failed checks, each with an inline Sign in button
    #: when access was refused.
    failed_channel_rows = List(Instance(FailedChannelRow))

    #: Live-palette stylesheet injected by the handler for HTML panes.
    details_css = Str()

    has_updates = Bool(False)
    has_new = Bool(False)

    #: True when one or more added channels could not be checked.
    has_failed_channels = Bool(False)

    #: Label for the Update button, naming how many plugins it will update.
    update_all_label = Str("Update plugins")

    #: Shared FIFO job queue (plugin-owned in the app, standalone otherwise).
    jobs = Instance(PluginJobsModel)

    #: Mirrored from ``jobs.busy`` so TraitsUI ``enabled_when``/``visible_when`` react.
    busy = Bool(False)

    #: Mirrored from ``jobs.status_text`` for the inline status line.
    status_text = Str()

    def _jobs_default(self):
        return PluginJobsModel()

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

    def traits_init(self):
        if self.jobs is not None:
            self.busy = self.jobs.busy
            self.status_text = self.jobs.status_text

        self._render_report()

    @observe("details_css")
    def _on_details_css_changed(self, event):
        if self.report is not None:
            self._render_report()

    def _render_report(self):
        report = self.report

        if report is None:
            return

        self.has_updates = bool(report.updates)
        self.has_new = bool(report.new_plugins)
        self.has_failed_channels = bool(report.failed_channels)
        count = len(report.updates)
        self.update_all_label = format_update_button_label(count)
        self.updates_heading = (
            "1 update available" if count == 1 else f"{count} updates available"
        )
        css_text = self.details_css or DEFAULT_DETAILS_CSS

        if report.updates:
            rows = []

            for name, installed, latest in report.updates:
                chan = _channel_label(report.update_channels.get(name, ""))
                rows.append(
                    f"<tr>"
                    f"<td><b>{html.escape(name)}</b></td>"
                    f"<td>{html.escape(installed)} &rarr; {html.escape(latest)}</td>"
                    f"<td class='meta'>{html.escape(chan)}</td>"
                    f"</tr>"
                )

            self.updates_html = (
                f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
                f"<style>{css_text}</style></head><body>"
                f"<table>{''.join(rows)}</table></body></html>"
            )
        else:
            self.updates_html = ""

        if report.new_plugins:
            body = (
                "<br>".join(
                    f"<b>{html.escape(name)}</b> (v{html.escape(version)})"
                    for name, version in report.new_plugins
                )
                + NEW_PLUGINS_HINT
            )
            self.new_plugins_html = (
                f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
                f"<style>{css_text}</style></head><body>{body}</body></html>"
            )
        else:
            self.new_plugins_html = ""

        if report.failed_channels:
            lines = []
            failed_rows = []

            for name, access_refused in report.failed_channels:
                escaped = html.escape(name)
                url = report.failed_channel_urls.get(name, "")

                if access_refused:
                    lines.append(
                        f"{escaped} could not be checked. "
                        f"Sign in from Manage Plugins &gt; Browse Plugins…"
                    )
                    glyph = ICON_LOCK
                    msg = f"{name} could not be checked."
                else:
                    lines.append(f"{escaped} could not be reached.")
                    glyph = ICON_SYNC_PROBLEM
                    msg = f"{name} could not be reached."

                failed_rows.append(
                    FailedChannelRow(
                        channel_name=name,
                        channel_url=url,
                        access_refused=access_refused,
                        status_glyph=glyph,
                        message=msg,
                    )
                )

            self.failed_channels_html = "<br>".join(lines)
            self.failed_channel_rows = failed_rows
        else:
            self.failed_channels_html = ""
            self.failed_channel_rows = []

    def do_update_all(self):
        """Worker-thread safe: upgrade every listed update to the latest
        channel version via ``upgrade_package`` so the controller can apply
        each result live (``hot_load_installed``). Returns
        ([(name, EnvChangeResult) successes], [(name, error) failures])."""
        return run_bulk_update(self.report.updates, self.report.update_channels)


def run_bulk_update(updates, update_channels):
    """Worker-thread safe: upgrade every ``(name, installed, latest)`` entry
    using ``update_channels`` without retaining a dialog model reference."""
    succeeded, failed = [], []

    for name, _installed, latest in updates:
        try:
            installed = {
                normalize_package_name(pkg): ver
                for pkg, ver in package_installer.installed_plugin_dists().items()
            }
        except InstallError:
            installed = {}

        if installed.get(normalize_package_name(name)) == latest:
            succeeded.append(
                (
                    name,
                    package_installer.EnvChangeResult(
                        name=name,
                        diff=EnvDiff({}, {}, {}),
                        requires_relaunch=False,
                    ),
                )
            )
            continue

        channel_url = update_channels.get(name)

        try:
            succeeded.append(
                (name, package_installer.upgrade_package(name, channel_url))
            )
        except InstallError as e:
            logger.warning(f"update of {name} failed: {e}")
            failed.append((name, str(e)))

    return succeeded, failed
