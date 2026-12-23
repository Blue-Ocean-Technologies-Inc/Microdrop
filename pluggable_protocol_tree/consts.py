# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Package-level constants for the pluggable protocol tree.

Follows the MicroDrop convention: PKG derived from __name__, topic constants
defined here, ACTOR_TOPIC_DICT aggregating the listener-->topic map."""

# Standard library imports.
import os
import time
from pathlib import Path

# Third-party imports.
from pydantic import BaseModel, Field

# Microdrop package imports.
from device_viewer.consts import (
    CALIBRATION_DATA,
    DEVICE_VIEWER_GEOMETRY_CHANGED,
    DEVICE_VIEWER_MEDIA_CAPTURED,
    DEVICE_VIEWER_STATE_CHANGED,
    PHASE_NAVIGATION_MODE,
    PHASE_NAVIGATION_REQUEST,  # noqa: F401  # re-exported
    PHASE_NAVIGATION_STATE,
    PROTOCOL_GRID_DISPLAY_STATE,  # noqa: F401  # re-exported
    PROTOCOL_RUNNING,
    STEP_PARAMS_COMMIT,
)
from dropbot_controller.consts import (
    CAPACITANCE_UPDATED,
    DROPBOT_CONNECTED,
    DROPBOT_DISCONNECTED,
    DROPBOT_STATE_UPDATED,
    HARDWARE_LIMITS_UPDATED,
    REALTIME_MODE_UPDATED,
)
from electrode_controller.consts import (
    ELECTRODES_STATE_APPLIED,  # noqa: F401  # re-exported
    ELECTRODES_STATE_CHANGE,
)
from microdrop_application.consts import ADVANCED_MODE_CHANGE
from microdrop_status_bar.consts import ICON_PRIORITY_DEFAULT
from notifications.consts import TONE_COMPLETION, TONE_NONE, NotificationCategorySpec
from pluggable_protocol_tree.models.cell_sync import (
    ProtocolTreeAddStepPublisher,
    ProtocolTreeRowSelectedPublisher,
    ProtocolTreeSetCellPublisher,
)
from pluggable_protocol_tree.models.report_contributions import (
    ProtocolLoggingDataContributionPublisher,
    ProtocolLoggingMetadataContributionPublisher,
)
from remote_join_status.consts import REMOTE_JOIN_RESYNC_REQUEST

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher

PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

current_folder_path = os.path.dirname(os.path.abspath(__file__))

# Envisage extension point id (registered in plugin.py)
PROTOCOL_COLUMNS = f"{PKG}.protocol_columns"

# Settings-dialog category id for the tree's Protocol Settings tab.
# Other plugins anchoring panes to this tab import the constant (the
# sanctioned constants-only cross-import), not the category object.
PROTOCOL_TREE_PREFERENCES_TAB_ID = "microdrop.protocol_tree.preferences"

# The Protocol Settings pane's id: what opens the Settings dialog on its tab.
PROTOCOL_TREE_PREFERENCES_PANE_ID = "microdrop.protocol_tree.preferences_pane"

# File > Experiments submenu id; other plugins add experiment actions to it.
EXPERIMENTS_MENU_ID = f"{PKG}.experiments_menu"

# File > Protocol submenu id; other plugins order their submenus after it.
PROTOCOL_MENU_ID = f"{PKG}.protocol_menu"

# Clipboard MIME type for copy/cut/paste of protocol rows
PROTOCOL_ROWS_MIME = "application/x-microdrop-rows+json"

# Drag MIME type for moving rows within the protocol tree: the dragged rows'
# paths, never their contents — a drop moves the live rows.
PROTOCOL_ROW_PATHS_DRAG_MIME = "application/x-microdrop-row-paths+json"

# How long a row drag hovers a collapsed group before the tree expands it.
DROP_AUTO_EXPAND_DELAY_MS = 700

# QFileDialog name filter shared by save / load / import dialogs
PROTOCOL_FILE_DIALOG_FILTER = "Protocol JSON (*.json)"

# Accepted extensions and maximum size inspected on file drag-and-drop.
PROTOCOL_FILE_EXTENSIONS = (".json",)
PROTOCOL_DROP_MAX_BYTES = 10 * 1024 * 1024

# ProtocolPreferences defaults (ported from protocol_grid with the
# preferences model, #419 / PPT-14.1).
DEFAULT_REALTIME_SETTLING_SECONDS = 1.0
DEFAULT_LOGS_SETTLING_SECONDS = 3.0
# Slider bounds for those preference fields.
SETTLING_TIME_MIN_S = 0.5
SETTLING_TIME_MAX_S = 15.0

# When the Message column shows a step's or a group's message: the
# ProtocolPreferences values, worded as the Settings dialog lists them.
MESSAGE_BEFORE_STEP = "Before the step"
MESSAGE_AFTER_STEP = "After the step"
MESSAGE_BEFORE_GROUP = "Before the group"
MESSAGE_AFTER_GROUP = "After the group"

# protocol_metadata keys of the protocol's own operator messages, shown once
# per run: before its first step and after it finishes.
PROTOCOL_START_MESSAGE_KEY = "protocol_start_message"
PROTOCOL_END_MESSAGE_KEY = "protocol_end_message"

# protocol_metadata keys of the timing preference in force when the protocol
# got its first step message and its first group message.
STEP_MESSAGE_TIMING_KEY = "step_message_timing"
GROUP_MESSAGE_TIMING_KEY = "group_message_timing"

# Quiet period after the last protocol edit before AutoSave writes the file
# (#966): long enough to batch a burst of edits into one write.
PROTOCOL_AUTOSAVE_DEBOUNCE_S = 1.5

# The AutoSave glyph sits right of the status bar's device glyphs.
PROTOCOL_AUTOSAVE_STATUS_BAR_PRIORITY = ICON_PRIORITY_DEFAULT + 1

# Tooltip of the AutoSave glyph and checkbox while AutoSave is off.
PROTOCOL_AUTOSAVE_INACTIVE_TOOLTIP = "Click to <b>enable</b> AutoSave"

# Bounds for the per-column acknowledgement-wait times configured in the
# Protocol Settings tab (#427). 0 = don't wait for the ack; no upper
# bound (the grid editor clamps inf to a huge finite spinbox maximum).
ACK_TIMEOUT_MIN_S = 0.0
ACK_TIMEOUT_MAX_S = float("inf")
# Stored sentinel for "wait forever" (shown as ∞ in the grid). Finite
# because the preference dict round-trips through literal_eval, which
# rejects float("inf"); consumers translate it to an unbounded wait.
ACK_WAIT_FOREVER = -1.0

# Fields whose change triggers an auto-recalc of Route Reps Dur while the
# row is in Route-Reps-controlled mode (see ProtocolTreePane.
# _reconcile_repeat_duration_for_row).
REPEAT_DURATION_RECALC_TRIGGERS = frozenset(
    {
        "route_repetitions",
        "duration_s",
        "trail_length",
        "trail_overlay",
        "routes",
        "soft_start",
        "soft_end",
        "linear_repeats",
    }
)

# Step columns mirrored into the DV sidebar route executor (the tree side
# of the ProtocolTreeDisplayMessage.execution_params contract). A change to
# any of these on the selected step republishes display state so the DV
# sidebar reloads + rebaselines - protocol values supersede the sidebar.
DV_EXECUTION_PARAM_COL_IDS = frozenset(
    {
        "duration_s",
        "route_repetitions",
        "repeat_duration",
        "trail_length",
        "trail_overlay",
        "soft_start",
        "soft_end",
        "linear_repeats",
    }
)

# protocol_metadata / executor-scratch key carrying the per-device
# electrode-id -> channel map (written by the DV sync controller, read
# by phase publishers).
ELECTRODE_TO_CHANNEL_KEY = "electrode_to_channel"

# Run-scratch keys marking channel-map problems already logged this run, so
# the routes handler reports them once instead of on every phase: a flag for
# a missing map, and the set of electrode ids a partial map does not cover.
MISSING_CHANNEL_MAP_REPORTED_KEY = "_missing_channel_map_reported"
UNMAPPED_ELECTRODES_REPORTED_KEY = "_unmapped_electrodes_reported"

# Builtin step column holding the ids of the electrodes actuated for the step.
ELECTRODES_COL_ID = "electrodes"

# Persistence schema version
PERSISTENCE_SCHEMA_VERSION = 1

# Fill Pattern dialog: the pattern kinds, the default new-step count for an
# alternating fill, and the ceiling on steps one fill may create or set (a
# fat-fingered increment must not insert thousands of rows).
STEP_PATTERN_RAMP = "Ramp"
STEP_PATTERN_ALTERNATE = "Alternate"
STEP_PATTERN_MODES = (STEP_PATTERN_RAMP, STEP_PATTERN_ALTERNATE)
STEP_PATTERN_DEFAULT_CREATE_COUNT = 4
STEP_PATTERN_MAX_STEPS = 500
# Tree-scoped shortcut opening the dialog; shown in its menu entry and on the
# quick-action button's tooltip.
STEP_PATTERN_SHORTCUT = "Ctrl+Shift+F"

# Protocol edit history (undo/redo): pane-scoped shortcuts, bound once on the
# protocol pane and shown on the quick-action buttons' tooltips, and how many
# edits the history keeps before forgetting the oldest.
PROTOCOL_UNDO_SHORTCUT = "Ctrl+Z"
PROTOCOL_REDO_SHORTCUTS = ("Ctrl+Y", "Ctrl+Shift+Z")
PROTOCOL_HISTORY_MAX_ENTRIES = 100

# Topic constants (no executor topics yet — added in PPT-2)
# Reserved namespace for future use:
PROTOCOL_TOPIC_PREFIX = "microdrop/protocol_tree"

# PPT-10.2: tree -> DV slim display message
PROTOCOL_TREE_DISPLAY_STATE = "ui/protocol_tree_display_state"

# Generic per-cell sync between the tree and column-owning plugin panes
# (payload contracts + publishers in models/cell_sync.py): row_selected
# broadcasts the selected step's uuid + every column's serialized value;
# set_cell writes one value back into a step's cell.
PROTOCOL_TREE_ROW_SELECTED = "ui/protocol_tree/row_selected"
PROTOCOL_TREE_SET_CELL = "ui/protocol_tree/set_cell"
PROTOCOL_TREE_ADD_STEP = "ui/protocol_tree/add_step"

# Report-contribution topics: any plugin may publish extra report content
# while a protocol run is logging (dropped silently outside a run).
# Metadata payload: flat JSON object merged into the report's Metadata
# table. Data payload: flat JSON object appended as a data row — numeric
# columns automatically get a Data Summary row + a per-step Data Trends
# chart, and every column lands in the persisted data_<t>.json/.csv;
# step_idx/step_id are stamped from the currently running step when the
# payload omits them.
PROTOCOL_LOGGING_METADATA_CONTRIBUTION = f"{PROTOCOL_TOPIC_PREFIX}/logging/metadata"
PROTOCOL_LOGGING_DATA_CONTRIBUTION = f"{PROTOCOL_TOPIC_PREFIX}/logging/data"

# Public endpoints for contributing plugins (validated flat-mapping
# payloads; contracts in models/report_contributions.py).
protocol_logging_metadata_contribution_publisher = (
    ProtocolLoggingMetadataContributionPublisher(
        topic=PROTOCOL_LOGGING_METADATA_CONTRIBUTION
    )
)
protocol_logging_data_contribution_publisher = ProtocolLoggingDataContributionPublisher(
    topic=PROTOCOL_LOGGING_DATA_CONTRIBUTION
)

protocol_tree_row_selected_publisher = ProtocolTreeRowSelectedPublisher(
    topic=PROTOCOL_TREE_ROW_SELECTED
)
protocol_tree_set_cell_publisher = ProtocolTreeSetCellPublisher(
    topic=PROTOCOL_TREE_SET_CELL
)
protocol_tree_add_step_publisher = ProtocolTreeAddStepPublisher(
    topic=PROTOCOL_TREE_ADD_STEP
)

SYNC_LISTENER_NAME = "protocol_tree_dv_sync_listener"

# Protocol tree mirror between a portable's GUI and the laptop joined to it.
# Exactly one side is in charge: the laptop while it holds the portable's
# input lock, the portable otherwise. The portable always sends its protocol
# and run state; the laptop sends its edits and run requests only while in
# charge, and the portable takes them only from the lock holder.

# Protocol tree -> the other side: the whole protocol after each settled
# edit, and the portable's protocol after it applied the laptop's. A tree
# receiving it shows the same protocol without sending it back, unless it
# already shows that revision.
PROTOCOL_TREE_MIRROR = "ui/protocol_tree/mirror"

# A joining laptop -> the portable: send me your protocol. Answered with a
# PROTOCOL_TREE_MIRROR, so the laptop opens showing the portable's protocol.
PROTOCOL_TREE_MIRROR_REQUEST = "ui/protocol_tree/mirror_request"

# The laptop in charge -> the portable: press this run control, the
# portable running the protocol as if pressed there (start skips the
# portable's pre-flight check: the laptop ran its own).
PROTOCOL_TREE_RUN_REQUEST = "ui/protocol_tree/run_request"

# The portable -> the laptop: each executor event of its runs, which the
# laptop replays into its own status display.
PROTOCOL_TREE_RUN_STATE = "ui/protocol_tree/run_state"

# The portable -> the laptop whose run request it did not run: why, which
# the laptop shows as a notice.
PROTOCOL_TREE_RUN_REFUSED = "ui/protocol_tree/run_refused"

PROTOCOL_MIRROR_LISTENER_NAME = "protocol_tree_mirror_listener"

# Quiet period after the last protocol edit before the mirror is sent:
# batches a burst of edits (typing, a drag) into one message.
PROTOCOL_MIRROR_DEBOUNCE_S = 0.5

# Seconds between reads of the join lease and the input lock.
PROTOCOL_LOCK_POLL_INTERVAL_S = 2.0

# How long the portable waits for the protocol a laptop pressed Run on (the
# mirror and the run request travel apart) before refusing the run, and how
# often (ms) it checks meanwhile.
RUN_REQUEST_PROTOCOL_WAIT_S = 2.0
RUN_REQUEST_PROTOCOL_CHECK_MS = 100

# What the laptop is told when the portable refused its Run for showing
# another protocol.
RUN_REFUSED_DIFFERENT_PROTOCOL = "Portable has a different protocol — try Run again"

# How long (ms) that notice shows on the laptop before closing itself.
RUN_REFUSED_NOTICE_MS = 8000

# Tooltip over the joined laptop's run controls while the portable is in
# charge.
PORTABLE_IN_CONTROL_TOOLTIP = "Portable is in control — lock it to edit from here"

# PROTOCOL_TREE_RUN_REQUEST actions.
RUN_ACTION_START = "start"
RUN_ACTION_TOGGLE_PAUSE = "toggle_pause"
RUN_ACTION_PAUSE = "pause"
RUN_ACTION_STOP = "stop"

# Executor events mirrored to the laptop (ExecutorSignals trait names).
MIRRORED_EXECUTOR_EVENTS = (
    "protocol_started",
    "protocol_paused",
    "protocol_resumed",
    "protocol_finished",
    "protocol_aborted",
    "protocol_error",
    "protocol_wait_started",
    "protocol_wait_elapsed",
    "protocol_wait_finished",
    "ack_wait_started",
    "ack_wait_finished",
    "operator_wait_started",
    "operator_wait_finished",
    "step_started",
    "step_finished",
    "step_repetition",
    "protocol_repetition_finished",
    "phase_started",
    "phase_extended",
    "dyn_phase_started",
    "dyn_idle_entered",
)

# Every GUI running a protocol -> anyone: the PUBLISHED_RUN_EVENTS of its
# runs, whether or not a laptop is joined (PROTOCOL_TREE_RUN_STATE serves the
# join mirror only).
PROTOCOL_TREE_RUN_EVENT = "ui/protocol_tree/run_event"

# Executor events published on PROTOCOL_TREE_RUN_EVENT (ExecutorSignals trait
# names). The per-phase and ack-wait ones are left out: several come with each
# phase, from the executor's worker.
PUBLISHED_RUN_EVENTS = (
    "protocol_wait_started",
    "protocol_wait_finished",
    "protocol_started",
    "protocol_paused",
    "protocol_resumed",
    "operator_wait_started",
    "operator_wait_finished",
    "step_repetition",
    "step_started",
    "step_finished",
    "protocol_repetition_finished",
    "protocol_finished",
    "protocol_aborted",
    "protocol_error",
)


class ProtocolTreeMirrorMessage(BaseModel):
    """Payload for PROTOCOL_TREE_MIRROR."""

    # Id of the publishing tree's mirror, so it can skip its echo.
    origin: str

    # Host name of the sending computer: the portable takes a laptop's
    # protocol only while that computer holds its input lock.
    host: str = ""

    # SHA-256 of the protocol's rows and messages (``snapshot_protocol``):
    # a tree already showing that revision applies nothing.
    revision: str

    # The protocol in the save format, as JSON text: kept as text so values
    # JSON alone allows (NaN) arrive unchanged.
    protocol: str

    # The sender's protocol name, shown by a joined laptop.
    protocol_name: str = ""

    # Origin of the PROTOCOL_TREE_MIRROR_REQUEST this answers; None when
    # sent after an edit.
    answer_to: str | None = None


class ProtocolTreeMirrorRequestMessage(BaseModel):
    """Payload for PROTOCOL_TREE_MIRROR_REQUEST."""

    # Id of the asking tree's mirror, so it does not answer itself.
    origin: str


class ProtocolTreeRunRequestMessage(BaseModel):
    """Payload for PROTOCOL_TREE_RUN_REQUEST."""

    origin: str

    # Host name of the asking computer, checked against the lock holder.
    host: str

    # One of the RUN_ACTION_* values.
    action: str

    # RUN_ACTION_START only: what the laptop's run would have started with.
    start_step_path: list[int] | None = None
    run_paths: list[list[int]] | None = None
    repeats: int = 1
    preview_mode: bool = False

    # RUN_ACTION_START only: the portable's revision of the protocol the
    # laptop pressed Run on; the portable starts only while it shows it.
    revision: str = ""


class ProtocolTreeRunStateMessage(BaseModel):
    """Payload for PROTOCOL_TREE_RUN_STATE."""

    origin: str

    # The ExecutorSignals event (one of MIRRORED_EXECUTOR_EVENTS).
    event: str

    # The event's value as JSON text, rows as {"row": <uuid>} (text keeps
    # an infinite ack-wait timeout).
    payload: str

    # The run's scope (executor.run_paths), so the laptop counts its steps.
    run_paths: list[list[int]] | None = None


class ProtocolTreeRunRefusedMessage(BaseModel):
    """Payload for PROTOCOL_TREE_RUN_REFUSED."""

    origin: str

    # Origin of the refused PROTOCOL_TREE_RUN_REQUEST: only that laptop
    # shows the notice.
    answer_to: str

    # The refused RUN_ACTION_* value.
    action: str

    # Why, as the laptop shows it.
    reason: str


class ProtocolStepRepetition(BaseModel):
    """One repeating group or step around the current step."""

    name: str

    # 1-based.
    index: int
    total: int


class ProtocolRunRepetition(BaseModel):
    """Which repetitions a run is in."""

    # The current step's repeating ancestors and itself, outermost first.
    steps: list[ProtocolStepRepetition] = []

    # Whole-protocol repetitions; the total is None until the first completes.
    protocol_completed: int = 0
    protocol_total: int | None = None


class ProtocolRunEventMessage(BaseModel):
    """Payload for PROTOCOL_TREE_RUN_EVENT."""

    # The ExecutorSignals event (one of PUBLISHED_RUN_EVENTS).
    event: str

    # The executor's id of the run.
    run_id: str

    # Uuids of the step last started and of the groups holding it, outermost
    # first; empty before the first step. step_repetition comes just before
    # its step_started, so it still names the previous step.
    step_id: str = ""
    group_ids: list[str] = []

    repetition: ProtocolRunRepetition

    # What the operator is being asked, oldest first; empty while the run
    # waits for no answer.
    operator_prompts: list[str] = []

    # Unix time (s) of the event.
    timestamp: float = Field(default_factory=time.time)


protocol_tree_mirror_publisher = ValidatedTopicPublisher(
    topic=PROTOCOL_TREE_MIRROR, validator_class=ProtocolTreeMirrorMessage
)
protocol_tree_mirror_request_publisher = ValidatedTopicPublisher(
    topic=PROTOCOL_TREE_MIRROR_REQUEST,
    validator_class=ProtocolTreeMirrorRequestMessage,
)
protocol_tree_run_request_publisher = ValidatedTopicPublisher(
    topic=PROTOCOL_TREE_RUN_REQUEST, validator_class=ProtocolTreeRunRequestMessage
)
protocol_tree_run_state_publisher = ValidatedTopicPublisher(
    topic=PROTOCOL_TREE_RUN_STATE, validator_class=ProtocolTreeRunStateMessage
)
protocol_tree_run_refused_publisher = ValidatedTopicPublisher(
    topic=PROTOCOL_TREE_RUN_REFUSED, validator_class=ProtocolTreeRunRefusedMessage
)
protocol_tree_run_event_publisher = ValidatedTopicPublisher(
    topic=PROTOCOL_TREE_RUN_EVENT, validator_class=ProtocolRunEventMessage
)


# DropBot signals sent once the app-globals state the pre-flight checks read
# has been written: the sync listener re-checks on them.
PREFLIGHT_HARDWARE_TOPICS = (HARDWARE_LIMITS_UPDATED, DROPBOT_STATE_UPDATED)
EXECUTOR_LISTENER_NAME = "pluggable_protocol_tree_executor_listener"
LOGGING_LISTENER_NAME = "protocol_tree_logging_listener"

ACTOR_TOPIC_DICT = {
    SYNC_LISTENER_NAME: [
        DEVICE_VIEWER_STATE_CHANGED,
        DEVICE_VIEWER_GEOMETRY_CHANGED,
        PROTOCOL_RUNNING,
        PHASE_NAVIGATION_MODE,
        PHASE_NAVIGATION_STATE,
        REALTIME_MODE_UPDATED,
        STEP_PARAMS_COMMIT,
        ADVANCED_MODE_CHANGE,
        PROTOCOL_TREE_SET_CELL,
        PROTOCOL_TREE_ADD_STEP,
        DROPBOT_CONNECTED,
        DROPBOT_DISCONNECTED,
        *PREFLIGHT_HARDWARE_TOPICS,
    ],
    LOGGING_LISTENER_NAME: [
        CAPACITANCE_UPDATED,
        ELECTRODES_STATE_CHANGE,
        DEVICE_VIEWER_MEDIA_CAPTURED,
        CALIBRATION_DATA,
        PROTOCOL_LOGGING_METADATA_CONTRIBUTION,
        PROTOCOL_LOGGING_DATA_CONTRIBUTION,
    ],
    PROTOCOL_MIRROR_LISTENER_NAME: [
        PROTOCOL_TREE_MIRROR,
        PROTOCOL_TREE_MIRROR_REQUEST,
        PROTOCOL_TREE_RUN_REQUEST,
        PROTOCOL_TREE_RUN_STATE,
        PROTOCOL_TREE_RUN_REFUSED,
        # A joined laptop's link to the portable is back: ask again.
        REMOTE_JOIN_RESYNC_REQUEST,
    ],
}

# Envisage extension point — plugins contribute IQuickAction instances
# (see interfaces/i_quick_action.py) that render as buttons on the
# pluggable tree's quick-actions toolbar. Tree plugin ships zero
# builtins; all contributions come from sibling plugins.
PROTOCOL_QUICK_ACTIONS = f"{PKG}.protocol_quick_actions"

#: Help > Tutorials page, built from resources/protocol_tree.src.html.
PROTOCOL_TREE_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "protocol_tree.html"
)

#: Help > Tutorials page, built from resources/protocol_files.src.html.
PROTOCOL_FILES_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "protocol_files.html"
)

#: A run report written: its card in the notifications drawer, one per
#: report, quiet since the Run Summary Generated dialog already said so.
RUN_REPORTS_CATEGORY_ID = f"{PKG}.run_reports"
RUN_REPORT_CARD_TITLE = "Report generated"
RUN_REPORT_SHOW_LABEL = "Show"

#: A run that finished all its steps, with the completion chime; an
#: aborted or failed run is not posted here.
PROTOCOL_FINISHED_CATEGORY_ID = f"{PKG}.protocol_finished"
PROTOCOL_FINISHED_CARD_TITLE = "Protocol finished"

NOTIFICATION_CATEGORY_SPECS = [
    NotificationCategorySpec(
        id=PROTOCOL_FINISHED_CATEGORY_ID,
        group="Protocol",
        label="Protocol finished",
        description="A run finishes all of its steps.",
        tone=TONE_COMPLETION,
    ),
    NotificationCategorySpec(
        id=RUN_REPORTS_CATEGORY_ID,
        group="Protocol",
        label="Run reports",
        description="A run's report written, with a button to open it.",
        popup=False,
        tone=TONE_NONE,
    ),
]

# ---------------------------------------------------------------------------
# app_globals keys (stored in APP_GLOBALS_REDIS_HASH via the redis client)
# ---------------------------------------------------------------------------
#: The effective protocols folder (the PROTOCOL_REPO_DIR preference), so
#: other plugins can find saved protocols without reading this plugin's
#: preferences.
PROTOCOL_REPO_DIR_KEY = "microdrop.protocol_repo.dir"

#: When this instrument's runs show step and group messages (its message timing
#: preferences), as ``{STEP_MESSAGE_TIMING_KEY: ..., GROUP_MESSAGE_TIMING_KEY:
#: ...}``: a joined laptop's runs follow these, not the laptop's own.
MESSAGE_TIMINGS_KEY = "microdrop.protocol.message_timings"

APP_GLOBALS_KEYS = [
    PROTOCOL_REPO_DIR_KEY,
    MESSAGE_TIMINGS_KEY,
]
