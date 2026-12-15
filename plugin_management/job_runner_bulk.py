# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Bulk plugin update submission of ``PluginJobRunner``."""

# Local imports.
from .errors import InstallError
from .hot_load import unload_for_change
from .job_cards import install_success_detail, short_error_cause


class BulkUpdateMixin:
    """Bulk update for ``PluginJobRunner`` (needs its ``application``,
    ``_make_card``, ``_resolve_manager``, ``_hot_load``,
    ``_reenable_from_disk`` and ``_submit_with_card``)."""

    def submit_bulk_update(self, updates, *, work):
        """Unload updated plugins when the job starts, run the bulk update, and
        report via card."""
        names = [name for name, _installed, _latest in updates]
        count = len(updates)
        noun = "plugin" if count == 1 else "plugins"
        card = self._make_card()

        def prepare():
            manager = self._resolve_manager()

            if manager is None or self.application is None:
                return

            norm = manager._norm_dist
            updating = {norm(name) for name in names}

            for (
                manifest_name,
                _label,
                dist_name,
                _groups,
            ) in manager.installed_plugins():
                if norm(dist_name) in updating:
                    unload_for_change(
                        manager, self.application, manifest_name, dist_name
                    )

        def on_success(result):
            succeeded, failed = result

            for name, _err in failed:
                self._reenable_from_disk(name)

            refusals = []

            for name, change in succeeded:
                reason = self._hot_load(name, change.diff)

                if reason is not None:
                    refusals.append((name, reason))

            relaunch_reason = "; ".join(
                f"{name}: {reason}" for name, reason in refusals
            )

            if not failed:
                ok = not refusals
                card.post_success(
                    f"Updated {count} {noun}",
                    install_success_detail(ok, relaunch_reason),
                )

                return

            causes = "; ".join(
                f"{name}: {short_error_cause(InstallError(err))}"
                for name, err in failed
            )

            if succeeded:
                detail = causes

                if relaunch_reason:
                    detail = (
                        f"{causes}. {install_success_detail(False, relaunch_reason)}"
                    )

                card.post_failure(
                    f"Updated {len(succeeded)} of {count} plugins", detail
                )
            else:
                card.post_failure("Plugin update failed", causes)

        def on_error(exc):
            for name in names:
                self._reenable_from_disk(name)

            card.post_failure("Plugin update failed", exc)

        return self._submit_with_card(
            f"Updating {count} {noun}…",
            work,
            card,
            f"Updating {count} {noun}",
            ", ".join(names),
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
        )
