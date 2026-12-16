# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The device-agnostic part of a self-test hub's message contract.

A device's own ``consts`` module holds its contract: it subclasses the
``Base*`` schemas with its board state, uses the others as they are, and
declares its topics and publishers. Validate a message with the DEVICE's
class: Pydantic drops the fields a ``Base*`` class does not know.

Keep this module free of Qt, TraitsUI and device driver imports: the
headless backends import it.
"""

# Standard library imports.
from typing import Literal

# Third-party imports.
from pydantic import BaseModel, Field

#: Preflight / board diagnostics reply ``error`` while another step holds
#: the board; the frontend keeps its last checklist and polls again.
PREFLIGHT_BOARD_BUSY_ERROR = "board busy"

# Outcome words of a test row.
OUTCOME_NONE = "–"
OUTCOME_QUEUED = "queued"
OUTCOME_RUNNING = "running..."
OUTCOME_NOT_RUN = "not run"
OUTCOME_PASS = "pass"
OUTCOME_FAIL = "FAIL"
OUTCOME_ERROR = "ERROR"
OUTCOME_STOPPED = "stopped"
OUTCOME_INFO_DONE = "done (no verdict)"
OUTCOME_NO_VERDICT = "n/a"

#: The hub's output views; a run opens the Report.
OUTPUT_VIEW_REPORT = "Report"
OUTPUT_VIEW_PLOTS = "Plots"
OUTPUT_VIEW_BOTH = "Both"

# --------------------------------------------------------------------- #
# Topic factories                                                        #
# --------------------------------------------------------------------- #

# Requests (frontend -> the device's backend).


def self_test_run_topic(device):
    """Request: run tests (the device's run request payload)."""
    return f"{device}/requests/self_test_run"


def self_test_abort_topic(device):
    """Request: stop a run (SelfTestAbortRequest payload)."""
    return f"{device}/requests/self_test_abort"


def self_test_preflight_read_topic(device):
    """Request: read the board state; empty message."""
    return f"{device}/requests/self_test_preflight_read"


# Signals (the device's backend -> frontend).


def self_test_preflight_updated_topic(device):
    """Signal: the reply to a preflight read (the device's preflight
    payload)."""
    return f"{device}/signals/self_test_preflight_updated"


def self_test_progress_topic(device):
    """Signal: progress of the running run (SelfTestProgress payload)."""
    return f"{device}/signals/self_test_progress"


def self_test_result_topic(device):
    """Signal: one finished test (SelfTestResult payload)."""
    return f"{device}/signals/self_test_result"


def self_test_finished_topic(device):
    """Signal: the end of a run (the device's finished payload)."""
    return f"{device}/signals/self_test_finished"


# --------------------------------------------------------------------- #
# Message schemas                                                        #
# --------------------------------------------------------------------- #


class BaseSelfTestRunRequest(BaseModel):
    """Run the listed tests in this order."""

    run_id: str = Field(min_length=1)
    #: Names from the device's test catalogue; validated by the backend.
    tests: list[str] = Field(min_length=1)
    #: Per-test keyword overrides, e.g. ``{"test_voltage": {"n": 5}}``.
    test_kwargs: dict[str, dict[str, float | int | bool]] = {}
    #: Started by Run all.
    run_all: bool = False


class SelfTestAbortRequest(BaseModel):
    """Stop the running test at its next step; the restore still runs."""

    #: Empty aborts whatever run is in progress.
    run_id: str = ""


class BaseSelfTestPreflight(BaseModel):
    """The hub's own state in a preflight reply, so a reopened panel can
    resync; a device adds its board state for the pre-run checklist."""

    running: bool = False
    #: The run in progress, empty when idle.
    run_id: str = ""
    error: str = ""


class SelfTestProgress(BaseModel):
    """Progress of the running run; ``index``/``total`` span the whole
    run, not one test."""

    run_id: str
    #: "choreography" = a between-test step, e.g. preparing the board or
    #: restoring it (described in ``text``); start/step/done = the test's
    #: own events.
    phase: Literal["choreography", "start", "step", "done"]
    index: int = 0
    total: int = 0
    name: str = ""
    step: int | None = None
    steps: int | None = None
    text: str = ""
    error: bool = False
    cancelled: bool = False


class SelfTestResult(BaseModel):
    """One finished test."""

    run_id: str
    name: str
    title: str
    #: None = the test gives no verdict (info tests, errors, no data).
    verdict: bool | None = None
    duration: float | None = None
    utc_timestamp: str = ""
    error: str = ""
    cancelled: bool = False
    restore_errors: list[str] = []
    #: The test's result dict, JSON-safe; the traceback goes to the log.
    result: dict = {}
    #: Where the backend saved this test's JSON (reference only).
    results_path: str = ""


class BaseSelfTestFinished(BaseModel):
    """Exactly one per run request, always the run's last message."""

    run_id: str
    #: Set when the run never started; nothing else happened.
    refused_reason: str = ""
    cancelled: bool = False
    #: A failure that ended the run early, e.g. a disconnect.
    error: str = ""
    #: What the restore did, or why it was skipped.
    restore_note: str = ""
    verdicts: dict[str, bool | None] = {}
    #: The backend folder holding this run's JSON files (reference only).
    directory: str = ""


#: Frontend self-test history storage.
HISTORY_DIRECTORY = "Self-Tests"
HISTORY_FILENAME = "run.json"
HISTORY_SCHEMA_VERSION = 1
HISTORY_FOLDER_FORMAT = "%Y_%m_%d-%H_%M_%S"
HISTORY_DATE_FORMAT = "%Y-%m-%d %H:%M"
HISTORY_REPORT_STEM = "report"
HISTORY_TRASH_PACKAGE = "send2trash"
HISTORY_TRASH_FEATURE = "Delete self-test runs"
HISTORY_REPORT_DELAY_S = 0.05
HISTORY_TABLE_HEIGHT_PX = 170
#: Enough of a device's id to tell two apart; the tooltip has all of it.
HISTORY_DEVICE_ID_LENGTH = 8
