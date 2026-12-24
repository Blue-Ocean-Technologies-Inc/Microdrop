# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Operator-message column.

Stores a free-text message on each row. A step's message pauses the run and
shows it in a dialog with "Continue" and "Stay Paused", before or after the
step; a group's does so once around all of its repetitions, before its first
step or after its last. Which side is the operator's choice in Protocol
Settings (``step_message_timing`` / ``group_message_timing``), read when the
row is reached. An empty message is a no-op.

The run's step/phase timers stay frozen until the operator picks Continue.
Choosing Stay Paused (or dismissing the dialog) leaves the run parked, for the
toolbar's Resume or Stop.

The protocol's own start and end messages are not rows of this column: see
``models/protocol_messages.py``.

Threading: the hooks run on the executor's worker threads, but Qt dialogs must
be created on the GUI thread. The confirm() call is therefore marshaled there
with ``GUI.invoke_later`` while the worker blocks in ``ctx.wait`` on a
``threading.Event`` the dialog callback sets.
"""

# Standard library imports.
import threading

# Third-party imports.
from redis.exceptions import RedisError

# Enthought library imports.
from pyface.api import GUI
from traits.api import Instance, Str

# Microdrop package imports.
from microdrop_application.dialogs.base_message_dialog import BaseMessageDialog
from microdrop_application.dialogs.pyface_wrapper import YES, confirm
from microdrop_application.helpers import get_microdrop_redis_globals_manager
from pluggable_protocol_tree.consts import (
    GROUP_MESSAGE_TIMING_KEY,
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
    MESSAGE_TIMINGS_KEY,
    STEP_MESSAGE_TIMING_KEY,
)
from pluggable_protocol_tree.models.column import (
    BaseColumnHandler,
    BaseColumnModel,
    Column,
)
from pluggable_protocol_tree.preflight.checks import ColumnCheck, Result
from pluggable_protocol_tree.services.preferences import ProtocolPreferences
from pluggable_protocol_tree.views.columns.string_edit import StringEditColumnView

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Ids of the pre-flight checks of the step and the group messages' timing.
STEP_TIMING_CHECK = "message_timing:step"
GROUP_TIMING_CHECK = "message_timing:group"


class MsgPromptColumnModel(BaseColumnModel):
    """Free-text message shown to the operator at the row's step or group.

    Empty string (the default) means "no prompt" — the handler skips the
    pause entirely.
    """

    def trait_for_row(self):
        return Str()


class MsgPromptColumnHandler(BaseColumnHandler):
    """Pauses the protocol and prompts the operator around a step or group."""

    #: After every other column's hooks, so a message after a step shows once
    #: its captures and checks are done.
    priority = 95

    #: Where the message timings are read from.
    preferences = Instance(ProtocolPreferences)

    #: Set once the operator picks Continue. A new one per prompt: a dialog
    #: left open by a Resume elsewhere must not answer the next prompt.
    _wait_for_dialog_event = Instance(threading.Event, ())

    def _preferences_default(self):
        return ProtocolPreferences()

    def preflight_checks(self, context):
        """Warn when the run's messages will show at another time than the
        protocol was written for. A joined laptop's runs happen on the
        portable, by the portable's timings."""
        joined = is_joined_remote()
        kinds = [
            (STEP_TIMING_CHECK, "step", context.run_steps(), STEP_MESSAGE_TIMING_KEY),
            (GROUP_TIMING_CHECK, "group", context.groups, GROUP_MESSAGE_TIMING_KEY),
        ]
        kinds = [
            kind for kind in kinds if any(row.get("message_prompt") for row in kind[2])
        ]

        if not kinds:
            return []

        timings = _portable_timings() if joined else self.preferences.message_timings()

        return [
            _timing_check(
                check_id,
                noun,
                intended=context.protocol_metadata.get(key),
                actual=timings.get(key),
                computer="The portable" if joined else "This computer",
            )
            for check_id, noun, _rows, key in kinds
        ]

    def on_pre_step(self, row, ctx):
        if self.preferences.step_message_timing == MESSAGE_BEFORE_STEP:
            self._prompt(row, ctx, ctx.protocol, "Before Step")

    def on_post_step(self, row, ctx):
        # A seek cut the step short: the operator moved on from it.
        if ctx.protocol.cursor.resume_target is not None:
            return

        if self.preferences.step_message_timing == MESSAGE_AFTER_STEP:
            self._prompt(row, ctx, ctx.protocol, "After Step")

    def on_group_start(self, row, ctx):
        if self.preferences.group_message_timing == MESSAGE_BEFORE_GROUP:
            self._prompt(row, ctx, ctx, "Before Group")

    def on_group_end(self, row, ctx):
        if self.preferences.group_message_timing == MESSAGE_AFTER_GROUP:
            self._prompt(row, ctx, ctx, "After Group")

    def _prompt(self, row, ctx, protocol, moment):
        """Hold the run behind ``row``'s message until the operator continues.

        No-op without a message. ``ctx`` is the hook's own context and
        ``protocol`` the run's; ``moment`` opens the dialog's title."""
        message = row.message_prompt

        if not message:
            return

        if protocol.stop_event.is_set():
            logger.warning("Message prompt skipped since protocol stopped")

            return

        continued = self._wait_for_dialog_event = threading.Event()
        title = f"{moment} {row.dotted_path()}: {row.name}"
        prompt = f"{title}: {message}"

        #: The open dialog, touched on the GUI thread only.
        open_dialogs = []
        #: Set once the run went on, so closing the dialog answers nothing.
        run_went_on = threading.Event()

        def _user_prompt():
            # Only "Continue" releases the worker parked in ctx.wait below;
            # "Stay Paused" and any dismissal leave the run paused.
            choice = confirm(
                None,
                message=message,
                yes_label="Continue",
                no_label="Stay Paused",
                title=title,
                on_created=open_dialogs.append,
            )
            open_dialogs.clear()

            if choice == YES:
                logger.info(f"Message prompt ({title}): operator chose Continue")
                continued.set()
            else:
                logger.info(
                    f"Message prompt ({title}): operator left the run paused "
                    f"(choice={choice})"
                )

                # Answered: from here on it is an ordinary pause.
                if protocol.signals is not None and not run_went_on.is_set():
                    protocol.signals.operator_wait_finished = prompt

        def _close_prompt():
            for dialog in open_dialogs:
                logger.info(f"Message prompt ({title}): closed, the run went on")
                dialog.close_with_result(BaseMessageDialog.RESULT_CANCEL)

        # Headless/test runs have no event loop: run inline, matching
        # ProtocolContext.prompt_gui.
        if protocol.signals is None:
            _user_prompt()
            ctx.wait(events=[continued, protocol.stop_event], prompt=prompt)

            return

        GUI.invoke_later(_user_prompt)

        try:
            ctx.wait(events=[continued, protocol.stop_event], prompt=prompt)
        finally:
            run_went_on.set()

            # A joined computer can resume or stop the run under the dialog.
            # Queued after the prompt, so it finds the dialog open.
            GUI.invoke_later(_close_prompt)


def _portable_timings():
    """The message timings the joined portable publishes; empty, so warned
    about as unknown, where they cannot be read."""
    try:
        return get_microdrop_redis_globals_manager().get(MESSAGE_TIMINGS_KEY) or {}
    except RedisError as error:
        logger.error(f"Pre-flight cannot read the portable's timings: {error}")

        return {}


def _timing_check(check_id, noun, intended, actual, computer):
    """Whether the ``noun`` ("step" or "group") messages show when the
    protocol means them to: ``intended`` against the ``actual`` timing of the
    ``computer`` that runs it (None: not known), worded as the preferences
    list them."""
    if not intended or intended == actual:
        result = Result(status="pass")

    else:
        # "Before the step" -> "before"
        meant = intended.split()[0].lower()
        written_for = (
            f"This protocol was written to show its {noun} messages {meant} the {noun}."
        )

        if actual:
            shows = actual.split()[0].lower()
            problem = f"Shows {shows} {noun}"
            tooltip = (
                f"{written_for} {computer} is set to show them {shows} the {noun}. "
                f'To change that, use "Show a {noun}\'s message" in its Protocol '
                f"Settings."
            )
        else:
            problem = f"{noun.capitalize()} message"
            tooltip = (
                f"{written_for} {computer} does not say when it shows them; it may "
                f"run an older MicroDrop."
            )

        result = Result(
            status="warn", problem=problem, detail=f"meant {meant}", tooltip=tooltip
        )

    return ColumnCheck(
        id=check_id,
        label=f"{noun.capitalize()} message",
        result=result,
        category="Protocol",
    )


def make_message_prompt_column():
    return Column(
        model=MsgPromptColumnModel(
            col_id="message_prompt",
            col_name="Message",
            default_value="",
        ),
        handler=MsgPromptColumnHandler(),
        view=StringEditColumnView(),
    )
