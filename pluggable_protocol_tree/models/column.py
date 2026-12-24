# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Base model, handler, and composite for columns.

The 80%-case types. Plugin authors typically subclass BaseColumnModel to
declare a typed trait (see Task 9+ for built-in examples), and use
BaseColumnHandler as-is or override only the hooks they need. Column
itself is the composite that traits-wires model/view/handler together.
"""

# Standard library imports.
from collections.abc import Sized

# Enthought library imports.
from pyface.qt.QtCore import Signal
from traits.api import (
    Any,
    Bool,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Str,
    observe,
    provides,
)

# Microdrop package imports.
from pluggable_protocol_tree.interfaces.i_column import (
    IColumn,
    IColumnHandler,
    IColumnModel,
    IColumnView,
)


@provides(IColumnModel)
class BaseColumnModel(HasTraits):
    col_id = Str(desc="Stable id — used for storage, slicing, hook lookup")
    col_name = Str(desc="Display label for the column header")
    default_value = Any(
        None, desc="Value used on new-row insertion and as load-fallback"
    )

    def trait_for_row(self):
        """Default: an Any trait seeded with default_value.

        Override in subclasses to use typed Traits (Float, Int, Str,
        List, ...) for proper validation and observer-friendliness.
        """
        return Any(self.default_value)

    def get_value(self, row):
        return getattr(row, self.col_id, None)

    def set_value(self, row, value):
        setattr(row, self.col_id, value)
        return True

    def cell_has_value(self, value):
        """Return whether a cell ``value`` of this column counts as set.

        A cell is empty when it is None, False, or a zero-length container
        (``""``, ``[]``, ``{}``, ``()``); anything else is a value, 0 and 0.0
        included, since numeric columns legitimately hold zero. A run skips
        the protocol-level hooks of a column none of its steps has a value
        for (``RowManager.unused_column_ids``). Override where a column has
        its own notion of empty.
        """
        if value is None or value is False:
            return False

        if isinstance(value, Sized):
            return len(value) > 0

        return True

    def serialize(self, value):
        """Identity for JSON-native types. Override for custom types."""
        return value

    def deserialize(self, raw):
        """Identity for JSON-native types. Override for custom types."""
        return raw


@provides(IColumnHandler)
class BaseColumnHandler(HasTraits):
    priority = Int(50)
    wait_for_topics = List(Str)
    #: Provider default (seconds) for this handler's acknowledgement
    #: wait, seeded into ProtocolPreferences.protocol_tree_ack_times
    #: (the Protocol Settings ack-wait grid) under the column's col_id.
    #: 0.0 (the default) = the column has no ack wait to configure.
    default_ack_time_s = Float(0.0)
    #: Live ack wait in seconds, read by on_step at wait time. The
    #: protocol dock pane pushes the Protocol Settings grid value here
    #: (ACK_WAIT_FOREVER arrives pre-mapped to float("inf")); until that
    #: first push it holds the provider default. 0 = don't wait.
    ack_time_s = Float(0.0)

    # These are re-assigned by Column.traits_init so the handler can
    # reach its peers. Plugin authors generally do not set these.
    model = Instance(IColumnModel)
    view = Instance(IColumnView)

    # Bound Qt signal handed to the handler by MvcTreeModel
    # (_wire_column_handlers_with_column_changed_signal). A handler emits
    # it to ask the tree model to repaint this whole column — used by
    # columns whose value derives from external state (e.g. the Force
    # column, which depends on calibration globals rather than row traits).
    # None until the model wires it.
    column_changed_signal = Instance(Signal)
    # Set when a column-dependency event (e.g. CALIBRATION_DATA) fires
    # before column_changed_signal has been wired, so the missed repaint
    # can be replayed the moment the signal arrives.
    trigger_column_change_when_wired = Bool(False)

    def _ack_time_s_default(self):
        return self.default_ack_time_s

    @observe("column_changed_signal")
    def _on_column_changed_signal_changed(self, event):
        # Replay a repaint that fired before the signal was wired: the
        # handler's dramatiq listener is live as soon as the column is
        # built, but MvcTreeModel wires this signal later, so an event
        # arriving in that window would otherwise be lost.
        if event.old is None and event.new and self.trigger_column_change_when_wired:
            self.column_changed_signal.emit()

    def on_interact(self, row, model, value):
        """Default edit behaviour: write through to the model."""
        return model.set_value(row, value)

    def on_bulk_interact(self, rows, model, value):
        """Default bulk edit: ``on_interact`` per row. Returns the rows
        written. Override to prompt once for the whole batch."""
        return [row for row in rows if self.on_interact(row, model, value)]

    def on_live_edit(self, row, ctx):
        """Re-apply this cell's value to hardware mid-run (issue #434).

        Called by the dock pane when the operator edits this column's cell
        on the CURRENTLY-RUNNING step while Advanced Mode is on. ``ctx`` is the
        live ``ProtocolContext`` (NOT a StepContext), so read ``ctx.preview_mode``
        directly. Runs on the GUI thread, so overrides should publish their
        setpoint fire-and-forget (no ctx.wait_for ack — there is no StepContext
        mailbox here). Default: no-op (the value applies the next time the step
        executes)."""
        pass

    def preflight_checks(self, context):
        """Return this column's pre-flight checks of the hardware it drives,
        as ``pluggable_protocol_tree.preflight.checks.ColumnCheck`` rows.

        ``context`` is the ``PreflightContext`` of the run about to start
        (its steps, scope and ``preview_mode``). Runs on the GUI thread
        before every run and after protocol edits, so read app_globals at
        most once per check, never per step. Default: no checks."""
        return []

    # The execution hooks — all no-ops by default. on_pre_protocol_start /
    # on_post_protocol_end fire once per run (bracketing all repetitions);
    # on_protocol_start / on_protocol_end fire once per repetition.
    # on_group_start / on_group_end bracket a group (see IColumnHandler).
    def on_pre_protocol_start(self, ctx):
        pass

    def on_protocol_start(self, ctx):
        pass

    def on_group_start(self, row, ctx):
        pass

    def on_group_end(self, row, ctx):
        pass

    def on_pre_step(self, row, ctx):
        pass

    def on_step(self, row, ctx):
        pass

    def on_post_step(self, row, ctx):
        pass

    def on_protocol_end(self, ctx):
        pass

    def on_post_protocol_end(self, ctx):
        pass


@provides(IColumn)
class Column(HasTraits):
    """Composite bundling model + view + handler.

    `traits_init` wires them together so view.model, handler.model,
    handler.view are all populated without the plugin author having to
    think about it. Re-assigning any of the three updates the wiring.
    """

    model = Instance(IColumnModel)
    view = Instance(IColumnView)
    handler = Instance(IColumnHandler)

    id = Str(
        desc="Identity of this column UNIT (model+view+handler) for unit-level; "
        "maps like the ack-wait grid. Defaults to the model's col_id; "
        "compound expansion overrides it so every synthesized field cell; "
        "reports the compound's base_id instead of its own field id."
    )
    preference_display_name = Str(
        desc="Name to use for this column in preferences panes"
    )

    def _id_default(self):
        return self.model.col_id

    def traits_init(self):
        if self.handler is None:
            self.handler = BaseColumnHandler()
        self.view.model = self.model
        self.handler.model = self.model
        self.handler.view = self.view

    @observe("model", post_init=True)
    def _on_model_change(self, event):
        self.view.model = self.model
        self.handler.model = self.model

    @observe("view", post_init=True)
    def _on_view_change(self, event):
        self.view.model = self.model
        self.handler.view = self.view

    @observe("handler", post_init=True)
    def _on_handler_change(self, event):
        self.handler.model = self.model
        self.handler.view = self.view
