# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Protocol preferences model + Settings-dialog pane.

Ported from ``protocol_grid.preferences`` (#419 / PPT-14.1).
``preferences_path`` ("microdrop.protocol") and every field name are kept
identical to the legacy model so persisted user settings carry over. The
legacy plugin keeps its own untouched copy — both plugins are standalone
until PPT-9 deletes protocol_grid.
"""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from apptools.preferences.api import PreferencesHelper
from envisage.ui.tasks.api import PreferencesCategory, PreferencesPane
from traits.api import (
    Bool,
    Dict,
    Directory,
    Enum,
    Float,
    HasTraits,
    Instance,
    List,
    Str,
    Union,
    observe,
)
from traits.etsconfig.api import ETSConfig
from traitsui.api import Group, Item, View

# Microdrop package imports.
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop style imports.
from microdrop_style.text_styles import preferences_group_style_sheet

# Microdrop utils imports.
from microdrop_utils.preferences_UI_helpers import create_grid_group
from microdrop_utils.redis_manager import RedisHashDictProxy
from microdrop_utils.remote_join import skip_app_globals_write_when_joined
from microdrop_utils.traitsui_qt_helpers import (
    DictFloatTableEditor,
    RangeWithViewHints,
)

# Local imports.
from ..consts import (
    ACK_TIMEOUT_MAX_S,
    ACK_TIMEOUT_MIN_S,
    ACK_WAIT_FOREVER,
    DEFAULT_LOGS_SETTLING_SECONDS,
    DEFAULT_REALTIME_SETTLING_SECONDS,
    GROUP_MESSAGE_TIMING_KEY,
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
    MESSAGE_TIMINGS_KEY,
    PROTOCOL_REPO_DIR_KEY,
    PROTOCOL_TREE_PREFERENCES_PANE_ID,
    PROTOCOL_TREE_PREFERENCES_TAB_ID,
    SETTLING_TIME_MAX_S,
    SETTLING_TIME_MIN_S,
    STEP_MESSAGE_TIMING_KEY,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ProtocolPreferences(PreferencesHelper):
    """Protocol-tree preferences helper.

    Distinct from the legacy ``protocol_grid.preferences.
    ProtocolPreferences`` but bound to the same "microdrop.protocol"
    node for settings continuity (see module docstring). In the full app
    the dock pane binds it to the application's preferences via
    ``ProtocolPreferences(preferences=app.preferences)``; constructed
    bare it falls back to the global default node (demos / headless
    tests — see ``ensure``)."""

    #### 'PreferencesHelper' interface ########################################

    # The path to the preference node that contains the preferences.
    preferences_path = "microdrop.protocol"

    #### Preferences ##########################################################
    realtime_mode_settling_time_s = RangeWithViewHints(
        value=DEFAULT_REALTIME_SETTLING_SECONDS,
        low=SETTLING_TIME_MIN_S,
        high=SETTLING_TIME_MAX_S,
        desc="Time to allow for realtime mode to settle pre protocol start",
    )

    logs_settling_time_s = RangeWithViewHints(
        value=DEFAULT_LOGS_SETTLING_SECONDS,
        low=SETTLING_TIME_MIN_S,
        high=SETTLING_TIME_MAX_S,
        desc="Time to allow logs post protocol end",
    )

    prompt_to_restore_realtime_mode = Bool(True)
    keep_realtime_mode_after_protocol = Bool(True)

    #: When the Message column shows a step's message.
    step_message_timing = Enum(MESSAGE_BEFORE_STEP, MESSAGE_AFTER_STEP)

    #: When it shows a group's: once around all of the group's repetitions.
    group_message_timing = Enum(MESSAGE_BEFORE_GROUP, MESSAGE_AFTER_GROUP)

    #: Hide the pre-flight check's unused-column warnings (columns whose
    #: protocol start/end actions a run skips because none of its steps
    #: uses them) wholesale. Formerly the run-start notice's "Do not show
    #: again" checkbox, so earlier choices carry over.
    suppress_unused_column_hooks_information = Bool(False)

    #: Check a run before it starts (the pre-flight pill and card); off
    #: hides the pill and starts every run unchecked.
    preflight_enabled = Bool(True)

    #: Programmatic preference (no Settings-dialog item): ids of the
    #: pre-flight warnings muted "Always". Reassign it to persist a change;
    #: an in-place edit is not saved.
    preflight_always_allowed = List(Str)

    #: Programmatic preference (no Settings-dialog item): the AutoSave
    #: glyph in the app status bar (#966). On by default.
    protocol_autosave_enabled = Bool(True)

    PROTOCOL_REPO_DIR = Directory()

    # Programmatic preference (no Settings-dialog item, like
    # PROTOCOL_REPO_DIR): {col_id: visible} map persisted by the
    # protocol tree's header right-click menu. Keyed by the per-cell
    # col_id — stable across display renames (col_name keying orphaned
    # saved entries when Routes became "Electrodes") and across column
    # reordering. A column absent from the map falls back to its
    # hidden_by_default flag; legacy col_name-keyed entries are read via
    # a fallback in the tree widget and rewritten on the next toggle.
    protocol_tree_column_visibility = Dict(Str, Bool)

    # Programmatic preference (no Settings-dialog item): the visual left-to-
    # right column order as a list of col_id, persisted when the user drags a
    # header section. Keyed by the same stable col_id as visibility, so order
    # survives display renames; col_ids absent from the saved list (columns
    # added since) keep their natural position at the end on restore.
    protocol_tree_column_order = List(Str)

    # Programmatic preferences (no Settings-dialog item): the last values
    # the user confirmed in the Import Legacy Protocol dialog, restored as
    # its initial state on the next open. Written on dialog accept, so
    # they persist even when the import itself is later cancelled or
    # fails validation.
    legacy_import_root_path = Str()
    legacy_import_device_svg_path = Str()
    legacy_import_protocol_path = Str()

    # {col_id: seconds} acknowledgement-wait time per wait-capable column
    # (issue #427), keyed by the stable col_id (base_id for compounds),
    # NOT the display col_name — the same key handlers resolve at run
    # time. Edited in the pane's Column Ack Wait Times grid; 0 = don't
    # wait, ACK_WAIT_FOREVER = wait forever. The dock pane seeds one
    # entry per assembled column whose handler declares a
    # default_ack_time_s (see seed_ack_times_from_columns) — the plugin
    # provider's value is the default, and user edits persisted on the
    # node are never overwritten.
    protocol_tree_ack_times = Dict(Str, Float)

    # Programmatic companion to protocol_tree_ack_times (no Settings
    # item): {col_id: display col_name} so the ack-wait grid shows
    # "Electrodes" / "Voltage (V)" while staying keyed by the stable
    # col_id. Refreshed on every seed — display names follow provider
    # renames, they are not user edits. Reverts to
    # protocol_tree_default_column_names (the default method below) so a
    # Settings-dialog revert rebuilds the grid with the right display
    # names alongside the reverted values, instead of blanking them.
    protocol_tree_column_names = Dict(Str, Str)

    # Persisted snapshots of the plugin providers' contributed values:
    # default_ack_time_s ({col_id: seconds}) and display name
    # ({col_id: col_name}). These are what a Settings-dialog revert
    # restores: reverting resets protocol_tree_ack_times /
    # protocol_tree_column_names to their defaults, and the default
    # methods below read these traits. Seeding rewrites each only when
    # the contributed values actually differ from what is stored — the
    # boot-time load of saved USER values never touches them (a
    # module-global backup tried this before and got overwritten with
    # the user's values on every launch, making revert a no-op).
    protocol_tree_default_ack_times = Dict(Str, Float, no_revert=True)
    protocol_tree_default_column_names = Dict(Str, Str, no_revert=True)

    def _protocol_tree_ack_times_default(self):
        # Copy: the live dict must not alias the snapshot dict.
        return dict(self.protocol_tree_default_ack_times)

    def _protocol_tree_column_names_default(self):
        # Copy: the live dict must not alias the snapshot dict.
        return dict(self.protocol_tree_default_column_names)

    def _PROTOCOL_REPO_DIR_default(self) -> Path:
        default_dir = Path(ETSConfig.user_data) / "Protocols"

        default_dir.mkdir(parents=True, exist_ok=True)

        logger.debug(f"Default repo directory is: {default_dir}")

        return default_dir

    def seed_ack_times_from_columns(self, columns) -> None:
        """Rebuild ``protocol_tree_ack_times`` from the column list: one
        entry per wait-capable column (handler declares a positive
        ``default_ack_time_s``), keyed by ``column.id`` (the model's
        col_id; base_id for compounds and their expanded field cells).
        A persisted user edit wins over the provider default; entries
        whose key matches no current column are dropped, so the grid
        always mirrors the live column set.
        ``protocol_tree_default_ack_times`` /
        ``protocol_tree_default_column_names`` (the revert snapshots) and
        ``protocol_tree_column_names`` (column.id -> display name) are
        rebuilt alongside — provider data, not user edits."""
        default_ack_times = {}
        default_column_names = {}

        for column in columns:
            default_ack_time_s = float(
                getattr(column.handler, "default_ack_time_s", 0.0) or 0.0
            )
            if default_ack_time_s <= 0:
                continue
            # Display name for the grid's key column. An optional
            # ``preference_display_name`` on the column overrides everything
            # (lets a column show a different label here than in the tree
            # header); otherwise single columns (incl. compound field cells)
            # carry col_name, an unexpanded compound shows its owner field's
            # label, and the id is the last resort. setdefault: a compound's
            # field cells share one id and arrive owner-first, so the owner's
            # label wins.
            field_specs = getattr(column.model, "field_specs", None)
            display_name = (
                getattr(column, "preference_display_name", "")
                or getattr(column.model, "col_name", "")
                or (field_specs()[0].col_name if field_specs else column.id)
            )
            default_column_names.setdefault(column.id, display_name)
            default_ack_times[column.id] = default_ack_time_s
        # User edits win over provider defaults for ack times; display
        # names are provider-only, so the live map mirrors the defaults.
        ack_times = {
            col_id: self.protocol_tree_ack_times.get(col_id, default_ack_time_s)
            for col_id, default_ack_time_s in default_ack_times.items()
        }
        if default_ack_times != self.protocol_tree_default_ack_times:
            self.protocol_tree_default_ack_times = default_ack_times
        if default_column_names != self.protocol_tree_default_column_names:
            self.protocol_tree_default_column_names = default_column_names
        if ack_times != self.protocol_tree_ack_times:
            self.protocol_tree_ack_times = ack_times
        if default_column_names != self.protocol_tree_column_names:
            self.protocol_tree_column_names = default_column_names

    def message_timings(self):
        """The two message timings by their protocol metadata key."""
        return {
            STEP_MESSAGE_TIMING_KEY: self.step_message_timing,
            GROUP_MESSAGE_TIMING_KEY: self.group_message_timing,
        }

    def reset_ack_times(self):
        """Set every column's ack wait back to its provider's default."""
        self.protocol_tree_ack_times = dict(self.protocol_tree_default_ack_times)


class ProtocolRepoDirPublisher(HasTraits):
    """Keep the effective protocols folder published in app globals under
    ``PROTOCOL_REPO_DIR_KEY``: once on ``publish()`` (plugin start) and
    whenever the ``PROTOCOL_REPO_DIR`` preference changes."""

    #: The preferences whose ``PROTOCOL_REPO_DIR`` is published; bound to
    #: the application's preferences, so an edit saved through any other
    #: helper on the node reaches it.
    preferences = Instance(ProtocolPreferences)

    #: The app-globals mapping written to; a plain dict stands in where
    #: there is no Redis.
    app_globals = Union(Instance(RedisHashDictProxy), Instance(dict))

    def _app_globals_default(self):
        return get_microdrop_redis_globals_manager()

    def publish(self):
        """Write the effective protocols folder to app globals."""
        # Paths on this computer; a joined frontend reads the host's own.
        if skip_app_globals_write_when_joined("the protocols folder"):
            return

        repo_dir = str(self.preferences.PROTOCOL_REPO_DIR)

        try:
            self.app_globals[PROTOCOL_REPO_DIR_KEY] = repo_dir
        except Exception as error:
            logger.warning(
                f"Could not publish the protocols folder {repo_dir} "
                f"(Redis unreachable?): {error}"
            )

    @observe("preferences:PROTOCOL_REPO_DIR")
    def _publish_changed_repo_dir(self, event):
        self.publish()


class MessageTimingsPublisher(HasTraits):
    """Keep this instrument's message timings published in app globals under
    ``MESSAGE_TIMINGS_KEY``, as ``ProtocolRepoDirPublisher`` does its folder:
    a joined laptop's pre-flight check judges the runs it starts by them."""

    #: The preferences whose timings are published.
    preferences = Instance(ProtocolPreferences)

    #: The app-globals mapping written to; a plain dict stands in where
    #: there is no Redis.
    app_globals = Union(Instance(RedisHashDictProxy), Instance(dict))

    def _app_globals_default(self):
        return get_microdrop_redis_globals_manager()

    def publish(self):
        """Write the message timings to app globals."""
        if skip_app_globals_write_when_joined("the message timings"):
            return

        try:
            self.app_globals[MESSAGE_TIMINGS_KEY] = self.preferences.message_timings()
        except Exception as error:
            logger.warning(
                f"Could not publish the message timings (Redis unreachable?): {error}"
            )

    @observe("preferences:[step_message_timing, group_message_timing]")
    def _publish_changed_timings(self, event):
        self.publish()


#: What a 0 s ack wait means, under the grid's heading or the card's title.
ACK_TIMES_HINT = "0 = don't wait"


def _ack_times_item():
    """The ack-wait table: one definition for every view of it."""
    return Item(
        "protocol_tree_ack_times",
        show_label=False,
        editor=DictFloatTableEditor(
            key_label="Column",
            value_label="Wait Time (s)",
            key_labels_name="protocol_tree_column_names",
            low=ACK_TIMEOUT_MIN_S,
            high=ACK_TIMEOUT_MAX_S,
            decimals=1,
            step=0.5,
            allow_infinity=True,
            infinity_value=ACK_WAIT_FOREVER,
            infinity_text="∞ (wait forever)",
        ),
    )


#: The ack-wait grid: the Settings pane's section.
ack_times_grid = Group(
    _ack_times_item(),
    label=f"Column Ack Wait Times ({ACK_TIMES_HINT})",
    show_border=True,
    style_sheet=preferences_group_style_sheet,
)

#: The bare grid, for the pre-flight card's settings face, which edits the
#: live preferences and shows its own title and hint.
ack_times_view = View(Group(_ack_times_item(), show_labels=False, show_border=False))


protocol_tree_tab = PreferencesCategory(
    id=PROTOCOL_TREE_PREFERENCES_TAB_ID,
    name="Protocol Settings",
    after="microdrop.device_viewer.preferences",
    before="microdrop.peripheral_settings",
)


class ProtocolPreferencesPane(PreferencesPane):
    """Settings-dialog pane for ProtocolPreferences, based on enthought
    envisage's preferences pane for the Attractors application."""

    #### 'PreferencesPane' interface ##########################################

    # The factory to use for creating the preferences model object.
    model_factory = ProtocolPreferences

    category = protocol_tree_tab.id

    id = PROTOCOL_TREE_PREFERENCES_PANE_ID

    general_protocol_settings_grid = create_grid_group(
        items=["realtime_mode_settling_time_s", "logs_settling_time_s"],
        label_text=[
            "Realtime Mode Pre-Protocol (s)",
            "Logs Accepted Post-Protocol (s)",
        ],
        group_label="Protocol Settling Times",
        group_show_border=True,
        group_style_sheet=preferences_group_style_sheet,
    )

    realtime_mode_settings_grid = create_grid_group(
        items=["prompt_to_restore_realtime_mode", "keep_realtime_mode_after_protocol"],
        label_text=["Prompt to keep Realtime Mode?", "Keep Realtime Mode active?"],
        group_label="Realtime Mode Persistence",
        group_show_border=True,
        group_style_sheet=preferences_group_style_sheet,
    )

    message_settings_grid = create_grid_group(
        items=["step_message_timing", "group_message_timing"],
        label_text=["Show a step's message", "Show a group's message"],
        group_label="Message Column",
        group_show_border=True,
        group_style_sheet=preferences_group_style_sheet,
    )

    dialog_settings = Group(
        Item("suppress_unused_column_hooks_information"),
        Item("preflight_enabled", label="Pre-flight check before runs"),
        label="Dialog Settings",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    view = View(
        Item("_"),  # Separator
        general_protocol_settings_grid,
        Item("_"),
        realtime_mode_settings_grid,
        Item("_"),
        message_settings_grid,
        Item("_"),
        dialog_settings,
        Item("_"),
        ack_times_grid,
        # Separator to space this out from further contributions to the pane.
        Item("_"),
        resizable=True,
    )
