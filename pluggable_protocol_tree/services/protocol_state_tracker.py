# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tracks current protocol file state and dirty bookkeeping.

Owned by ``ProtocolTreePane``. Observers on ``protocol_name`` and
``is_modified`` rewrite ``self.dock_pane.name`` so the title reflects
the loaded file and unsaved-changes state.

Dirty model is incremental against a baseline DataFrame snapshot:

  * ``reseed_baseline(manager)`` — called on save/load/new — copies
    ``manager.table`` and clears all per-cell + structure diff state.
  * ``on_cell_changed(path, col_id, manager)`` — O(1) incremental
    update; adds to or removes from a ``dirty_cells`` set depending on
    whether the new value matches the baseline.
  * ``on_structure_changed(manager)`` — O(N) walk that compares the
    current path set against the baseline; if paths now match
    (insert+delete or move+undo), it does a full rescan to reset
    ``dirty_cells`` correctly (since cell_changed didn't see moves).

``is_modified`` is therefore "we have at least one cell that differs
from baseline OR the structure differs" — reverting a cell to its
saved value, or undoing an insert/delete, naturally clears it.

The pane wires the ``dock_pane`` reference when the dock pane mounts;
in headless tests it stays ``None`` and the observers are no-ops.
"""

# Standard library imports.
import math
from pathlib import Path

# Third-party imports.
import pandas as pd

# Enthought library imports.
from traits.api import Any, Bool, Dict, Event, File, HasTraits, Instance, Str, observe

# Microdrop package imports.
from pluggable_protocol_tree.consts import MIRRORED_EXECUTOR_EVENTS, PKG_name
from pluggable_protocol_tree.execution.executor import ProtocolExecutor
from pluggable_protocol_tree.models.protocol_messages import (
    MESSAGE_METADATA_KEYS,
    protocol_messages,
)
from pluggable_protocol_tree.models.protocol_run_state import ProtocolRunState

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _values_equal(a, b) -> bool:
    """Cell-value equality that handles list / dict (Python ==) and NaN.

    ``nan == nan`` is False by IEEE rule but for dirty-tracking we want
    them equal (both "missing"). Lists and dicts compare with normal
    Python equality, which is what we want for routes/electrodes.
    """
    a_is_nan = isinstance(a, float) and math.isnan(a)
    b_is_nan = isinstance(b, float) and math.isnan(b)
    if a_is_nan or b_is_nan:
        return a_is_nan and b_is_nan
    try:
        return bool(a == b)
    except (ValueError, TypeError):
        return False


class PluggableProtocolStateTracker(HasTraits):
    protocol_name = Str("untitled")
    loaded_protocol_path = File("")
    is_modified = Bool(False)

    # True while a protocol run is in flight. Set by the pane's button
    # state machine (the same transitions that flip btn_stop), so
    # non-view collaborators — e.g. the dock pane's repeat-duration
    # reconciliation — can gate on run state without touching Qt.
    is_active = Bool(False)

    #: True from a run's end until its end-of-run dialogs are answered and its
    #: logging stopped; set by the pane, on the GUI thread.
    is_finishing = Bool(False)

    #: The executor whose runs ``run`` follows; None until the pane sets it.
    executor = Instance(ProtocolExecutor)

    #: Where the run stands, from the executor's own events: ahead of
    #: ``is_active``, which follows the buttons on the GUI thread.
    run = Instance(ProtocolRunState, ())

    #: Fired with an executor event's name once ``run`` has taken it in, on
    #: the thread that set it.
    run_event = Event(Str)

    modified_tag = Str(" [modified]")
    pkg_display_name = Str(PKG_name)

    # Duck-typed: anything with a writable `name` attribute. Avoids
    # importing pyface.DockPane just for an Instance() validator and
    # keeps the tracker headlessly testable with a plain stub.
    dock_pane = Any()

    # --- incremental diff state ---
    baseline_table = Instance(pd.DataFrame, allow_none=True)
    # frozenset of baseline path tuples; cached so on_structure_changed
    # doesn't rebuild it on every fire.
    baseline_paths = Any()
    # set[(path, col_id)] of cells currently differing from baseline.
    # In-place mutated by on_cell_changed; len() drives is_modified.
    dirty_cells = Any()
    # True when current path set != baseline path set. Incremental cell
    # updates are skipped while this is True (the path map is invalid);
    # on_structure_changed clears it via a full rescan once paths
    # re-align with baseline.
    structure_dirty = Bool(False)
    #: The protocol's own messages and recorded message timings at the baseline;
    #: they live in the protocol metadata, which the table does not cover.
    baseline_messages = Dict(Str, Str)
    #: True when the protocol's messages differ from the baseline's.
    messages_dirty = Bool(False)

    def traits_init(self):
        self.dirty_cells = set()
        self.baseline_paths = frozenset()
        # Empty baseline — any add/edit on the empty initial tree will
        # diverge and mark dirty. Reseed once the user saves/loads.
        self.baseline_table = pd.DataFrame()

    # --- display name ---

    def display_name(self) -> str:
        tag = self.modified_tag if self.is_modified else ""
        return f"{self.pkg_display_name}{'\t\t-\t\t'}{self.protocol_name}{tag}"

    def update_display_name(self) -> None:
        if self.dock_pane is None:
            return
        self.dock_pane.name = self.display_name()

    @observe("protocol_name, is_modified, dock_pane")
    def _on_display_relevant_change(self, event):
        self.update_display_name()

    # --- run state ---

    @observe("executor:run_id")
    def _on_run_started(self, event):
        self.run.begin(event.new)

    @observe(f"executor:signals:[{', '.join(MIRRORED_EXECUTOR_EVENTS)}]")
    def _on_executor_event(self, event):
        self.run.apply(event.name, event.new)
        self.run_event = event.name

    # --- baseline + incremental API ---

    def reseed_baseline(self, manager) -> None:
        """Snapshot ``manager.table`` as the new baseline and clear
        all per-cell + structure dirty state. Called from save / load
        / new.
        """
        self.baseline_table = manager.table.copy()
        self.baseline_paths = frozenset(self.baseline_table.index)
        self.baseline_messages = protocol_messages(
            manager.protocol_metadata, MESSAGE_METADATA_KEYS
        )
        self.dirty_cells = set()
        self.structure_dirty = False
        self.messages_dirty = False
        self.is_modified = False

    def on_cell_changed(self, path, col_id, manager) -> None:
        """O(1) incremental: compare the one edited cell against
        baseline and add/remove from ``dirty_cells`` accordingly.

        Skipped while ``structure_dirty`` is True — the path -> baseline
        cell map isn't trustworthy until structure re-aligns and we
        rescan.
        """
        if self.structure_dirty:
            return
        path = tuple(path)
        if path not in self.baseline_paths:
            # Cell exists in current tree but not in baseline — would
            # mean we got cell_changed without the corresponding
            # structure update. Mark structure dirty as a safety net.
            self.structure_dirty = True
            self._recompute_is_modified()
            return
        try:
            current = manager.table.at[path, col_id]
            baseline = self.baseline_table.at[path, col_id]
        except KeyError:
            return
        except ValueError:
            # pandas refuses scalar access on a table whose index or columns
            # are not unique (a duplicate path or column id). The cell cannot
            # be diffed; fall back to the structural comparison.
            logger.warning(
                f"Protocol table is not uniquely indexed; cannot diff cell "
                f"{path}/{col_id}, marking the structure dirty instead"
            )
            self.structure_dirty = True
            self._recompute_is_modified()
            return
        key = (path, col_id)
        if _values_equal(current, baseline):
            self.dirty_cells.discard(key)
        else:
            self.dirty_cells.add(key)
        self._recompute_is_modified()

    def on_structure_changed(self, manager) -> None:
        """O(N) walk: compare current path set to baseline.

        If paths now match baseline, do a full rescan of cell values to
        rebuild ``dirty_cells`` from scratch (covers moves and bulk
        writes where cell_changed wasn't fired per cell). If paths
        differ, just flip ``structure_dirty`` — the rescan deferred
        until paths re-align.
        """
        current_paths = frozenset(p for p, _row in manager._walk())
        if current_paths == self.baseline_paths:
            self._rescan_dirty_cells(manager)
            self.structure_dirty = False
        else:
            self.structure_dirty = True

        self.messages_dirty = (
            protocol_messages(manager.protocol_metadata, MESSAGE_METADATA_KEYS)
            != self.baseline_messages
        )
        self._recompute_is_modified()

    def _rescan_dirty_cells(self, manager) -> None:
        """Full O(N rows × M cols) compare; only called when paths
        match baseline (e.g. after move+undo or insert+delete)."""
        current = manager.table
        dirty = set()
        for path in self.baseline_paths:
            for col_id in self.baseline_table.columns:
                try:
                    cur_val = current.at[path, col_id]
                    base_val = self.baseline_table.at[path, col_id]
                except KeyError:
                    continue
                if not _values_equal(cur_val, base_val):
                    dirty.add((path, col_id))
        self.dirty_cells = dirty

    def _recompute_is_modified(self) -> None:
        self.is_modified = (
            bool(self.dirty_cells) or self.structure_dirty or self.messages_dirty
        )

    # --- file lifecycle (filename + path only; baseline reseed is
    # done by the caller alongside these so a single manager.table
    # snapshot serves both record-keeping and diff bookkeeping). ---

    def set_loaded(self, file_path: str) -> None:
        if not file_path:
            raise ValueError("set_loaded requires a non-empty file path")
        path = Path(file_path)
        self.loaded_protocol_path = str(path)
        self.protocol_name = path.stem
        logger.info(
            f"Protocol loaded: {self.protocol_name} ({self.loaded_protocol_path})"
        )

    def set_saved(self, file_path: str) -> None:
        if not file_path:
            raise ValueError("set_saved requires a non-empty file path")
        path = Path(file_path)
        self.loaded_protocol_path = str(path)
        self.protocol_name = path.stem
        logger.info(
            f"Protocol saved: {self.protocol_name} ({self.loaded_protocol_path})"
        )

    def reset(self) -> None:
        """Reset filename / path traits to defaults. Baseline + dirty
        state are reset separately via ``reseed_baseline`` (which needs
        the manager handle)."""
        self.reset_traits(["protocol_name", "loaded_protocol_path"])
        self.messages_dirty = False
        self.dirty_cells = set()
        self.structure_dirty = False
        self.is_modified = False
