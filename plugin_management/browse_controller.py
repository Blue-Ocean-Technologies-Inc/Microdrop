# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Handler for the Browse Plugins window: fetch the channel list on open and
install the selected package. The selected row's details fill automatically
(the model observes ``selected``). The model holds state/logic; this holds the
flow (dialogs, worker-thread progress).

Worker callables (fetch_data / do_install) must not touch model traits — they
return data and the GUI-thread callbacks apply it (model is mutated on the GUI
thread only)."""

# Enthought library imports.
from pyface.qt.QtGui import QFont
from pyface.qt.QtWidgets import QToolBar
from pyface.tasks.api import Task
from traits.api import Instance

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import (
    YES,
    confirm,
    escape_html_multiline,
    information,
)
from microdrop_application.dialogs.pyface_wrapper import error as error_dialog
from plugin_management.hot_load import hot_load_installed
from plugin_management.i_plugin_group_manager import IPluginGroupManager
from plugin_management.relaunch import finish_change

# Microdrop style imports.
from microdrop_style.button_styles import ICON_FONT_FAMILY

# Microdrop utils imports.
from microdrop_utils.threaded_progress import run_with_wait
from microdrop_utils.traitsui_qt_helpers import SafeCancelTableHandler

#: Point size of the Material Symbols glyph rendered on the Refresh toolbar button.
REFRESH_ICON_POINT_SIZE = 16


def style_icon_toolbar(control, point_size=REFRESH_ICON_POINT_SIZE):
    """Apply the Material Symbols icon font to every toolbar and its action
    buttons under ``control``.

    Setting the font on a ``QToolBar`` alone does not reach its child
    ``QToolButton``s once an application stylesheet is installed (Qt's
    ``QStyleSheetStyle`` breaks parent-to-child font inheritance), so apply
    it directly to each ``QAction`` and its button widget too.
    """
    if control is None:
        return

    font = QFont(ICON_FONT_FAMILY, point_size)

    for toolbar in control.findChildren(QToolBar):
        toolbar.setFont(font)

        for action in toolbar.actions():
            action.setFont(font)
            widget = toolbar.widgetForAction(action)

            if widget is not None:
                widget.setFont(font)


def _consent_html(pkg):
    name = escape_html_multiline(pkg.name)
    deps = (
        ", ".join(escape_html_multiline(d) for d in pkg.raw.get("depends", []))
        or "none"
    )
    return (
        f"<b>{name}</b> (v{escape_html_multiline(pkg.version)})<br><br>"
        f"Dependencies: {deps}<br><br>"
        f"<b>Warning:</b> installing runs third-party code that has not been "
        f"verified. Only install plugins you trust.<br><br>Install this plugin?"
    )


class BrowsePluginsHandler(SafeCancelTableHandler):
    """Fetches the channel list and installs the selected package."""

    task = Instance(Task)

    def init(self, info):
        super().init(info)  # Escape deselects instead of closing
        self._style_toolbar(info)
        self._load(info.object, message="Fetching available plugins…")
        return True

    def _style_toolbar(self, info):
        """Render the Refresh toolbar action as a Material Symbols glyph."""
        style_icon_toolbar(getattr(info.ui, "control", None), REFRESH_ICON_POINT_SIZE)

    def refresh(self, info):
        """Re-fetch the available-plugins list from the channel (the repo)."""
        self._load(info.object, message="Refreshing plugin list…")

    def _load(self, model, *, message):
        """Run the channel fetch on a worker, applying the result on the GUI
        thread. Shared by the initial open and the Refresh button."""
        run_with_wait(
            model.fetch_data,
            title="Loading plugins",
            message=message,
            on_success=lambda result: self._after_fetch(model, result),
            on_error=lambda e: error_dialog(
                parent=None, title="Could not load plugins", message=str(e)
            ),
        )

    def _after_fetch(self, model, result):
        data, stale = result
        model.set_packages(data, stale)  # GUI thread
        if stale:
            information(
                parent=None,
                title="Offline",
                message="Could not reach the plugin channel — showing the "
                "last cached list.",
            )

    def install_selected(self, info):
        model = info.object
        pkg = model.selected
        if pkg is None:
            information(
                parent=None, title="No selection", message="Select a plugin to install."
            )
            return
        if (
            confirm(
                parent=None,
                title="Install Plugin?",
                message=_consent_html(pkg),
                cancel=False,
            )
            != YES
        ):
            return
        run_with_wait(
            lambda: model.do_install(pkg.name, pkg.version),
            title="Installing plugin",
            message=f"Installing {pkg.name} {pkg.version}…",
            on_success=lambda r: self._finish_install(pkg, model, r),
            on_error=lambda e: error_dialog(
                parent=None, title="Install failed", message=str(e)
            ),
        )

    def _finish_install(self, pkg, model, result):
        """GUI thread: try to apply the install live, drop the now-installed
        row, then report — naming the refusal reason when a relaunch is
        still needed."""
        reason = self._hot_load(pkg.name, result)
        ok = reason is None
        model.drop_installed()
        name = escape_html_multiline(pkg.name)
        version = escape_html_multiline(pkg.version)
        verb = "Installed and enabled" if ok else "Installed"
        finish_change(self.task, f"{verb} <b>{name}</b> {version}.", ok, reason or "")

    def _hot_load(self, dist_name, result):
        """None when applied live; otherwise the refusal reason. Refuses
        whenever the live application or its group manager is unreachable —
        e.g. the standalone installer demo."""
        application = getattr(getattr(self.task, "window", None), "application", None)
        if application is None:
            return "no running application to load it into"
        manager = application.get_service(IPluginGroupManager)
        if manager is None:
            return "the plugin-group manager is unavailable"
        return hot_load_installed(application, manager, dist_name, result.diff)

    def do_close(self, info):
        info.ui.dispose()
