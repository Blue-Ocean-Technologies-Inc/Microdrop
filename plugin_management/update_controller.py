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
from pyface.api import GUI
from traits.api import Any, Callable, Instance, observe
from traitsui.api import Handler

# Local imports.
from .browse_channels_model import BrowseChannelsModel
from .browse_controller import BrowseChannelsController
from .browse_view import browse_view
from .dialog_styles import html_theme_css, mark_dialog_primary_button
from .dialog_touch_theme import attach_dialog_touch_theme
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

    #: Optional callback invoked when the user clicks Sign in on a failed
    #: channel row; defaults to opening Browse Plugins on that channel.
    on_sign_in = Callable()

    #: Model reference captured in ``init`` for observing failed-channel buttons.
    _model = Any(None)

    #: Retained Qt event filter for touch sizing, accessibility, and palette.
    _touch_theme_filter = Any(None)

    def init(self, info):
        self._model = info.object
        info.object.details_css = html_theme_css()
        control = getattr(info.ui, "control", None)
        mark_dialog_primary_button(control, "Update")
        self._touch_theme_filter = attach_dialog_touch_theme(
            control,
            on_refresh=self._on_touch_or_palette_refresh,
        )

        return True

    def _on_touch_or_palette_refresh(self, touch):
        if self._model is not None:
            self._model.details_css = html_theme_css()

    def _runner(self, model):
        if self.job_runner is not None:
            return self.job_runner

        return PluginJobRunner(
            jobs=model.jobs,
            application=self.application,
            manager=self.manager,
        )

    @observe("_model:failed_channel_rows:items:sign_in")
    def _on_failed_channel_sign_in(self, event):
        row = event.object
        GUI.invoke_later(self._handle_sign_in, row)

    def _handle_sign_in(self, row):
        if self.on_sign_in is not None:
            self.on_sign_in(row)

            return

        model = self._model
        jobs = model.jobs if model is not None else None
        browse_model = BrowseChannelsModel(jobs=jobs)

        if row.channel_url:
            browse_model.select_channel(row.channel_url)

        browse = BrowseChannelsController(
            model=browse_model,
            task=self.task,
            job_runner=self._runner(model) if model is not None else self.job_runner,
        )
        browse.edit_traits(view=browse_view, kind="livemodal")

    def closed(self, info, is_ok):
        if self._touch_theme_filter is not None:
            self._touch_theme_filter.detach()
            self._touch_theme_filter = None

        self._model = None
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
