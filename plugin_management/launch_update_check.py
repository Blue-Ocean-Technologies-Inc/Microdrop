# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Background plugin update check run once at launch."""

# Third-party imports.
import dramatiq

# Enthought library imports.
from pyface.api import GUI
from traits.api import Bool, HasTraits, observe

# Microdrop utils imports.
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

# Local imports.
from . import package_installer
from .errors import InstallError
from .update_controller import show_update_dialog
from .update_model import (
    compute_channels_update_report,
    fetch_added_channel_lists,
    installed_plugin_channels,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class LaunchUpdateCheckMixin(HasTraits):
    """Launch update check of ``PluginManagementPlugin`` (needs its
    ``application``, ``jobs`` and ``job_runner``)."""

    #: True once the launch update check has started (runs exactly once).
    _update_check_started = Bool(False)

    @observe("application:application_initialized")
    def _check_plugin_updates_on_launch(self, event):
        """Fetch every plugin channel in the background and, when an
        installed package has an update or new plugins appeared since the
        last launch, show the update dialog. Never blocks launch; offline
        (or any fetch failure) is silent. Colon-observe for the same
        reason as _restore_groups_on_launch above."""
        if self._update_check_started:
            return
        self._update_check_started = True
        self._make_update_check_actor().send()

    def _make_update_check_actor(self):
        """Declare the one-shot update-check actor on the shared broker.

        max_retries=0: a crash escaping the internal guards must not make
        the Retries middleware re-enqueue the check (repeated channel
        fetches, duplicate dialogs) — a failed check just waits for the
        next launch. It goes on this process's own queue: another process
        on the same Redis declares an actor of the same name, and would run
        the check (and show the dialog) for its own installation instead.
        """

        @dramatiq.actor(max_retries=0, queue_name=SESSION_LISTENER_QUEUE)
        def plugin_update_check():
            try:
                public, *added = package_installer.known_channel_urls()

                # Read the previous launch's copy BEFORE the fetch rewrites it.
                old = package_installer.read_cached_index(public)
                new = package_installer.search_channel(public)
                installed = package_installer.installed_plugin_dists()

                # Plugins from added channels are checked against their own
                # channel; channels that fail to list are reported so they do
                # not look up to date.
                added_lists, failed_channels = fetch_added_channel_lists(added)
                report = compute_channels_update_report(
                    [(public, old, new), *added_lists],
                    installed,
                    installed_plugin_channels(),
                    failed_channels=failed_channels,
                )

            except InstallError as e:
                logger.info(f"plugin update check skipped: {e}")
                return
            except Exception:
                # The design promises a silent, log-only skip on ANY failure —
                # e.g. the post-fetch cache write raising OSError (disk full /
                # read-only app home), which is not an InstallError.
                logger.exception("plugin update check failed unexpectedly")
                return

            if not report.has_content:
                logger.info("plugin update check: everything up to date")
                return
            logger.info(
                f"plugin update check: {len(report.updates)} update(s), "
                f"{len(report.new_plugins)} new plugin(s), "
                f"{len(report.failed_channels)} unchecked channel(s)"
            )
            GUI.invoke_later(
                show_update_dialog,
                report,
                self.application,
                self.jobs,
                self.job_runner,
            )

        return plugin_update_check
