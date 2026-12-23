# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""MCP tools that run the live protocol: start, pause, resume, stop, state."""

# Standard library imports.
from typing import Literal

# Microdrop package imports.
from pluggable_protocol_tree.consts import PKG
from pluggable_protocol_tree.services.protocol_run_service import REFUSED_NO_PANE

# Microdrop utils imports.
from microdrop_utils.mcp_contract import (
    REQUIRES_GUI,
    TIER_LIVE,
    TIER_READONLY,
    ToolArgs,
    mcp_tool,
)

#: Seconds a stop waits for the run to wind down before answering.
STOP_WAIT_S = 2.0


class RunProtocolArgs(ToolArgs):
    """Arguments of ``run_protocol``."""

    #: None follows the operator's Preview Mode checkbox.
    preview_mode: bool | None = None
    run_anyway: bool = False
    expected_revision: str | None = None


class ControlProtocolRunArgs(ToolArgs):
    """Arguments of ``control_protocol_run``."""

    action: Literal["pause", "resume", "stop"]


def _run_service(ctx):
    """Return the protocol tree's run service.

    Raises RuntimeError without the plugin; the service itself raises while
    no protocol pane is up to run anything.
    """
    application = ctx.application
    plugin = None if application is None else application.get_plugin(f"{PKG}.plugin")
    service = None if plugin is None else plugin.run_service

    if service is None:
        raise RuntimeError(REFUSED_NO_PANE)

    return service


@mcp_tool(
    "run_protocol",
    tier=TIER_LIVE,
    args=RunProtocolArgs,
    requires=(REQUIRES_GUI,),
    raw_result=True,
    description=(
        "Start the live protocol from the step selected in the tree (else the "
        "first), with the repeat count set in the GUI, after the pre-flight "
        "check. preview_mode true runs the steps without actuating electrodes, "
        "false drives the hardware; omitted, it follows the operator's Preview "
        "Mode checkbox. Every run, a preview included, ends by switching all "
        "electrodes off on a connected device. run_anyway proceeds past "
        "pre-flight warnings, never past failures. expected_revision (from "
        "get_current_protocol) refuses "
        "the run if the protocol changed since. Returns {started: true, run_id}, "
        "{started: false, preflight} with the findings, or {started: false, "
        "refused} with the reason. Returns once the run is started, not "
        "finished: follow it with get_protocol_run_state. After an error, a "
        "timeout above all, check get_protocol_run_state before trying again: "
        "the run may have started. Refused while the previous run is still "
        "finishing. A step with an operator message waits for the person at the "
        "instrument."
    ),
)
def run_protocol(ctx, args):
    service = _run_service(ctx)

    return ctx.run_on_gui(
        lambda: service.start(
            preview_mode=args.preview_mode,
            run_anyway=args.run_anyway,
            expected_revision=args.expected_revision,
        )
    )


@mcp_tool(
    "control_protocol_run",
    tier=TIER_LIVE,
    args=ControlProtocolRunArgs,
    requires=(REQUIRES_GUI,),
    raw_result=True,
    description=(
        "Pause, resume or stop the protocol run in progress. A pause takes "
        "effect at the next phase or step boundary. Pause and resume are refused "
        "while the screen is asking the operator something, which "
        "get_protocol_run_state shows as awaiting_operator. Returns the run state "
        "after "
        "the action, as get_protocol_run_state does, plus 'refused' with the "
        "reason when the action did not apply. A stop still winding down reads "
        "as the state it was in: poll get_protocol_run_state. On a computer "
        "joined to a portable, a stop returns 'forwarded': sent, not confirmed. "
        "Below the live tier, use stop_protocol_run to stop."
    ),
)
def control_protocol_run(ctx, args):
    service = _run_service(ctx)

    if args.action == "stop":
        return service.stop(wait_s=STOP_WAIT_S)

    return ctx.run_on_gui(service.pause if args.action == "pause" else service.resume)


@mcp_tool(
    "stop_protocol_run",
    tier=TIER_READONLY,
    # Read-only is only the tier that lets it through everywhere.
    annotations={"readOnlyHint": False, "destructiveHint": False},
    raw_result=True,
    description=(
        "Stop the protocol run in progress. Stopping is allowed at every safety "
        "tier. Returns at once with the run state, which may still read as "
        "before while the run winds down (poll get_protocol_run_state), plus "
        "'refused' with the reason when there was nothing to stop, or "
        "'forwarded' when it was sent, unconfirmed, to the portable this "
        "computer is joined to."
    ),
)
def stop_protocol_run(ctx, args):
    return _run_service(ctx).stop()


@mcp_tool(
    "get_protocol_run_state",
    tier=TIER_READONLY,
    requires=(REQUIRES_GUI,),
    raw_result=True,
    description=(
        "Read where the protocol run stands: state (idle, warming, running, "
        "paused, awaiting_operator, finishing, finished, stopped, failed), "
        "operator_prompts (what the person at the instrument is being asked, "
        "while awaiting_operator), run_id, step_id and step_name of "
        "the step last started, repetition (steps: the step's repeat chain, "
        "outermost first; protocol_completed and protocol_total: whole-protocol "
        "repetitions, the total null until the first completes), phase (index, "
        "total, idle) and last_outcome (finished, stopped or failed). finishing: "
        "the run ended, but its end-of-run dialogs or logging have not, and no "
        "new run may start. After a run ends, its last step stays until the "
        "next run."
    ),
)
def get_protocol_run_state(ctx, args):
    return _run_service(ctx).run_state()
