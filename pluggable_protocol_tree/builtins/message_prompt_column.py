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

# Enthought library imports.
from pyface.api import GUI
from traits.api import Instance, Str

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import YES, confirm
from pluggable_protocol_tree.consts import (
    GROUP_MESSAGE_TIMING_KEY,
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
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
        """Warn when this computer shows the run's messages at another time
        than the protocol was written for."""
        return [
            _timing_check(
                check_id, noun, context.protocol_metadata.get(timing_key), current
            )
            for check_id, noun, rows, timing_key, current in (
                (
                    STEP_TIMING_CHECK,
                    "step",
                    context.run_steps(),
                    STEP_MESSAGE_TIMING_KEY,
                    self.preferences.step_message_timing,
                ),
                (
                    GROUP_TIMING_CHECK,
                    "group",
                    context.groups,
                    GROUP_MESSAGE_TIMING_KEY,
                    self.preferences.group_message_timing,
                ),
            )
            if any(row.get("message_prompt") for row in rows)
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

        def _user_prompt():
            # Only "Continue" releases the worker parked in ctx.wait below;
            # "Stay Paused" and any dismissal leave the run paused.
            choice = confirm(
                None,
                message=message,
                yes_label="Continue",
                no_label="Stay Paused",
                title=title,
            )

            if choice == YES:
                logger.info(f"Message prompt ({title}): operator chose Continue")
                continued.set()
            else:
                logger.info(
                    f"Message prompt ({title}): operator left the run paused "
                    f"(choice={choice})"
                )

        # Headless/test runs have no event loop: run inline, matching
        # ProtocolContext.prompt_gui.
        if protocol.signals is None:
            _user_prompt()
        else:
            GUI.invoke_later(_user_prompt)

        ctx.wait(events=[continued, protocol.stop_event])


def _timing_check(check_id, noun, intended, current):
    """Whether the ``noun`` ("step" or "group") messages show when the
    protocol means them to: ``intended`` against ``current``, both worded as
    the preferences list them."""
    if not intended or intended == current:
        result = Result(status="pass")

    else:
        # "Before the step" -> "before"
        meant, now = (timing.split()[0].lower() for timing in (intended, current))
        result = Result(
            status="warn",
            problem=f"{noun.capitalize()} message",
            detail=f"{meant}, not {now}",
            tooltip=(
                f"This protocol was written to show its {noun} messages "
                f"{meant} the {noun}. This computer is set to show them {now} "
                f'the {noun}. To change that, use "Show a {noun}\'s message" in '
                f"Protocol Settings."
            ),
        )

    return ColumnCheck(
        id=check_id,
        label=f"{noun.capitalize()} messages",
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
