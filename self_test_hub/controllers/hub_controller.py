# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A hub panel's controller: buttons to the provider's request topics, the
report save behind its dialog, and the preflight polling while the
pre-flight check shows. The replies come back through the plugin's message
handler into the same model.

A plugin keeps ONE controller for its lifetime and reopens the panel
through it, so the model's buttons have exactly one set of observers: a
controller per open would outlive its closed panel (the UIInfo cycle) and
fire every button twice after a reopen."""

# Standard library imports.
import time
from pathlib import Path

# Enthought library imports.
from pyface.api import FileDialog
from pyface.timer.api import CallbackTimer
from traits.api import Float, Instance, Union, observe
from traitsui.api import Controller, View

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import file_dialog
from microdrop_application.helpers import get_current_experiment_directory

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.window_placement import fit_window_on_screen

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Board-state refresh period (s) while the pre-flight check shows; a read
#: goes out only once the previous one was answered, or after
#: PREFLIGHT_REPLY_TIMEOUT_S without a reply.
PREFLIGHT_POLL_S = 2.0
PREFLIGHT_REPLY_TIMEOUT_S = 5.0

#: Delay (s) of the state read after abandoning an unacknowledged run.
ABANDON_RESYNC_DELAY_S = 1.5


class BaseSelfTestHubController(Controller):
    """Buttons -> request topics, for a BaseSelfTestHubModel. Opening the
    panel asks the backend for its state, so a reopened panel resyncs to a
    run in progress."""

    #: The hub panel ``open_panel`` shows; a device supplies it. The shared
    #: default view stands in while it is None.
    panel_view = Instance(View)

    #: Polls the board state while the pre-flight check shows.
    preflight_timer = Instance(CallbackTimer)

    #: When the unanswered preflight read went out (time.monotonic());
    #: None once it was answered.
    preflight_read_sent_at = Union(None, Float)

    # ------------------------------------------------------------------ #
    # Panel                                                                #
    # ------------------------------------------------------------------ #

    def is_panel_open(self):
        return (
            self.info is not None
            and self.info.ui is not None
            and self.info.ui.control is not None
        )

    def open_panel(self, parent=None):
        """Open the hub panel, non-modal, or bring the open one to the
        front."""

        if self.is_panel_open():
            # TraitsUI's UI has no raise / activate call, nor has pyface for a
            # TraitsUI window: the Qt widget is the only handle.
            self.info.ui.control.raise_()
            self.info.ui.control.activateWindow()

            return

        view = self.panel_view

        if view is None:
            # Imported here: only an opened panel needs the view's editors.
            from ..views.hub_view import build_self_tests_view

            logger.warning(
                f"{type(self).__name__} has no panel_view; opening the shared view"
            )
            view = build_self_tests_view()

        self.edit_traits(view=view, parent=parent)

        fit_window_on_screen(self.info.ui.control)

    def close_panel(self):
        if self.is_panel_open():
            self.info.ui.dispose()

    def init(self, info):
        self._read_preflight()
        self._poll_while_preflight_pending()

        return True

    def closed(self, info, is_ok):
        self._stop_polling()

    # ------------------------------------------------------------------ #
    # Run                                                                  #
    # ------------------------------------------------------------------ #

    def request_run(self, tests, run_all=False):
        """Begin the pre-flight of ``tests``, once the device's own confirm
        allows it. Refused while a run or a pre-flight is in progress: not
        every caller is a button the panel disables."""

        if not self.model.idle:
            logger.info(
                f"Self-test request refused, the hub is busy: {', '.join(tests)}"
            )

            return

        if self._confirm_run(tests):
            self.model.request_preflight(tests, run_all=run_all)

    def _confirm_run(self, tests):
        """Whether a run of ``tests`` may go to its pre-flight. A device
        that asks the operator first says in the model's summary why a
        refused run did not start."""
        return True

    @observe("model:run_selected_button")
    def _run_selected(self, event):
        self.request_run(self.model.selected_test_names())

    @observe("model:run_all_button")
    def _run_all(self, event):
        self.request_run(self.model.all_test_names(), run_all=True)

    @observe("model:abort_button")
    def _abort(self, event):
        # An empty run_id stops whatever runs: the board's run is what the
        # operator sees, whichever run_id it carries.
        self.model.provider.abort_publisher.publish({"run_id": ""})

        if self.model.mark_aborting():
            CallbackTimer.single_shot(
                interval=ABANDON_RESYNC_DELAY_S, callback=self._read_preflight
            )

    # ------------------------------------------------------------------ #
    # Pre-flight                                                           #
    # ------------------------------------------------------------------ #

    @observe("model:preflight_pending")
    def _on_preflight_pending_changed(self, event):
        self._poll_while_preflight_pending()

    @observe("model:preflight:replied")
    def _on_preflight_replied(self, event):
        self.preflight_read_sent_at = None

    @observe("model:preflight:refresh_button")
    def _refresh(self, event):
        self._read_preflight()

    @observe("model:preflight:start_button")
    def _start(self, event):
        if not self.model.preflight.can_start:
            return

        request = self.model.start_run()

        if request is not None:
            self.model.provider.run_publisher.publish(request)

    @observe("model:preflight:cancel_button")
    def _cancel(self, event):
        self.model.cancel_preflight()

    # ------------------------------------------------------------------ #
    # Report                                                               #
    # ------------------------------------------------------------------ #

    @observe("model:save_report_button")
    def _save_report(self, event):
        formats = self.model.provider.report_formats

        if not formats:
            logger.error("Report not saved: the provider has no report_formats")
            self.model.outputs.report_status = "Not saved: no report format available"

            return

        _description, default_pattern = formats[0]

        path = file_dialog(
            parent=self._parent_control(),
            action="save",
            default_path=str(_default_report_path(Path(default_pattern).suffix)),
            wildcard="".join(
                FileDialog.create_wildcard(description, pattern)
                for description, pattern in formats
            ),
        )

        if path:
            self.model.outputs.save_report(path)

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _read_preflight(self):
        self.preflight_read_sent_at = time.monotonic()
        publish_message(topic=self.model.provider.preflight_read_topic, message="")

    def _poll_preflight(self):
        """One poll tick: read again unless the last read is unanswered
        (and not yet timed out), or the board is disconnected."""

        if not self.is_panel_open() or not self.model.preflight_pending:
            self._stop_polling()

            return

        sent_at = self.preflight_read_sent_at
        waiting = (
            sent_at is not None
            and time.monotonic() - sent_at < PREFLIGHT_REPLY_TIMEOUT_S
        )

        if not waiting and self.model.preflight.board_connected:
            self._read_preflight()

    def _poll_while_preflight_pending(self):
        if not self.is_panel_open() or not self.model.preflight_pending:
            self._stop_polling()

            return

        if self.preflight_timer is None:
            self.preflight_timer = CallbackTimer(
                interval=PREFLIGHT_POLL_S, callback=self._poll_preflight
            )
            self.preflight_timer.start()

    def _stop_polling(self):
        if self.preflight_timer is not None:
            self.preflight_timer.stop()
            self.preflight_timer = None

    def _parent_control(self):
        return self.info.ui.control if self.info is not None and self.info.ui else None


def _default_report_path(suffix):
    """A time-stamped report name in the current experiment folder, or the
    home folder when that cannot be looked up (no Redis)."""
    name = f"{time.strftime('self_test_report_%Y%m%d_%H%M%S')}{suffix}"

    try:
        return get_current_experiment_directory() / name

    except Exception:
        logger.debug("No experiment directory; offering the home folder", exc_info=True)

        return Path.home() / name
