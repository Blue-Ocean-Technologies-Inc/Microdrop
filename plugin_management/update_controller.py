# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Handler for the launch update-check dialog: Update All queues the bulk
update on the plugin job queue and closes immediately; notification cards
report progress and results. Later just closes."""

# Enthought library imports.
from traits.api import Any, Instance
from traitsui.api import Handler

# Local imports.
from .i_plugin_group_manager import IPluginGroupManager
from .job_runner import PluginJobRunner
from .update_model import run_bulk_update


def show_update_dialog(report, application, jobs=None, job_runner=None):
    """Open the update dialog for a non-empty report. GUI thread only —
    schedule via ``GUI.invoke_later`` from workers."""
    from .update_model import UpdateDialogModel
    from .update_view import make_update_view

    window = getattr(application, "active_window", None)
    task = getattr(window, "active_task", None)
    manager = (
        application.get_service(IPluginGroupManager)
        if application is not None
        else None
    )
    model_kwargs = {"report": report}

    if jobs is not None:
        model_kwargs["jobs"] = jobs

    model = UpdateDialogModel(**model_kwargs)
    model.edit_traits(
        view=make_update_view(len(report.updates)),
        handler=UpdateDialogHandler(
            task=task,
            application=application,
            manager=manager,
            job_runner=job_runner,
        ),
    )


class UpdateDialogHandler(Handler):
    """Queues the bulk update on the shared job queue and closes the dialog."""

    #: The active task (None-safe for standalone usage).
    task = Any(None)

    #: The Envisage application + PluginGroupManager service, used when no
    #: plugin-owned ``job_runner`` is provided.
    application = Any(None)
    manager = Any(None)

    #: Plugin-owned runner executing the bulk update and post-job GUI work.
    job_runner = Instance(PluginJobRunner)

    def _runner(self, model):
        if self.job_runner is not None:
            return self.job_runner

        return PluginJobRunner(
            jobs=model.jobs,
            application=self.application,
            manager=self.manager,
        )

    def closed(self, info, is_ok):
        info.object.jobs = None

    def update_all(self, info):
        model = info.object
        runner = self._runner(model)
        updates = list(model.report.updates)
        update_channels = dict(model.report.update_channels)
        runner.submit_bulk_update(
            updates,
            work=lambda: run_bulk_update(updates, update_channels),
        )
        info.ui.dispose()

    def do_close(self, info):
        info.ui.dispose()
