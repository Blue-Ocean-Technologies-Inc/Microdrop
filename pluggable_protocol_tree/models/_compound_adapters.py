# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Internal: adapter shims that present a compound column's per-field
state as single-cell Column components. Used by _assemble_columns
expansion. Not part of the public API — callers should never construct
these directly; build a CompoundColumn and let _assemble_columns expand it.
"""

# Enthought library imports.
from traits.api import Bool, DelegatesTo, Instance, Str, observe

# Local imports.
from ..interfaces.i_compound_column import (
    ICompoundColumnHandler,
    ICompoundColumnModel,
)
from .column import BaseColumnHandler, BaseColumnModel


class _CompoundFieldAdapter(BaseColumnModel):
    """Single-cell IColumnModel facade for one field of a compound model.

    col_id, col_name, default_value are inherited Trait attributes from
    BaseColumnModel — set them at construction. By convention
    field_id == col_id (could differ but no reason to).
    compound_base_id is cached at construction so persistence doesn't
    need to round-trip through compound_model.base_id at serialize time.
    """

    compound_model = Instance(ICompoundColumnModel)
    field_id = Str
    is_owner = Bool(False)
    compound_base_id = Str

    def trait_for_row(self):
        return self.compound_model.trait_for_field(self.field_id)

    def get_value(self, row):
        return self.compound_model.get_value(row, self.field_id)

    def set_value(self, row, value):
        return self.compound_model.set_value(row, self.field_id, value)

    def serialize(self, value):
        return self.compound_model.serialize(self.field_id, value)

    def deserialize(self, raw):
        return self.compound_model.deserialize(self.field_id, raw)


class _CompoundFieldHandlerAdapter(BaseColumnHandler):
    """Single-cell IColumnHandler facade. on_interact translates the
    single-field call into the compound handler's field-aware call.
    Execution hooks fire only on the OWNER field (is_owner=True) so the
    compound's on_step / on_pre_step / etc. run exactly once per row,
    not N times.

    priority and wait_for_topics are mirrored from the compound handler
    at construction time so the executor's subscription aggregation in
    PluggableProtocolTreePlugin.start() picks up the right topics.
    """

    compound_handler = Instance(ICompoundColumnHandler)
    compound_model = Instance(ICompoundColumnModel)
    field_id = Str
    is_owner = Bool(False)

    #: The ack contract is the COMPOUND handler's, shared by all of its
    #: field cells: its on_step is what actually waits, so the dock
    #: pane's grid push onto any cell's handler must land there, and the
    #: ack-wait grid seeds from its provider default. (Seeding keys by
    #: the unit id, identical for every cell, so seeing the default on
    #: each cell stays one grid row.) DelegatesTo replaces the inherited
    #: trait outright — BaseColumnHandler._ack_time_s_default is inert
    #: on this class; the compound handler's own default applies.
    ack_time_s = DelegatesTo("compound_handler")
    default_ack_time_s = DelegatesTo("compound_handler")

    @observe("column_changed_signal")
    def _forward_column_changed_signal(self, event):
        # The tree model wires its repaint signal onto the EXPANDED
        # handlers (this shim); forward it so the compound handler —
        # the object listening to external state — can emit it too.
        self.compound_handler.column_changed_signal = event.new

    def on_interact(self, row, model, value):
        # `model` is the per-field _CompoundFieldAdapter (passed in by
        # MvcTreeModel.setData via col.model). Ignore it — pass the real
        # compound_model to the compound handler so it sees its own model
        # type instead of the adapter wrapper.
        return self.compound_handler.on_interact(
            row,
            self.compound_model,
            self.field_id,
            value,
        )

    def on_pre_protocol_start(self, ctx):
        if self.is_owner:
            self.compound_handler.on_pre_protocol_start(ctx)

    def on_protocol_start(self, ctx):
        if self.is_owner:
            self.compound_handler.on_protocol_start(ctx)

    def on_group_start(self, row, ctx):
        if self.is_owner:
            self.compound_handler.on_group_start(row, ctx)

    def on_group_end(self, row, ctx):
        if self.is_owner:
            self.compound_handler.on_group_end(row, ctx)

    def on_pre_step(self, row, ctx):
        if self.is_owner:
            self.compound_handler.on_pre_step(row, ctx)

    def on_step(self, row, ctx):
        if self.is_owner:
            self.compound_handler.on_step(row, ctx)

    def on_post_step(self, row, ctx):
        if self.is_owner:
            self.compound_handler.on_post_step(row, ctx)

    def on_protocol_end(self, ctx):
        if self.is_owner:
            self.compound_handler.on_protocol_end(ctx)

    def on_post_protocol_end(self, ctx):
        if self.is_owner:
            self.compound_handler.on_post_protocol_end(ctx)

    def preflight_checks(self, context):
        # Owner-only: the pre-flight controller collects every expanded
        # cell's handler, so forwarding from each field would repeat the
        # compound's checks once per field.
        if self.is_owner:
            return self.compound_handler.preflight_checks(context)

        return []


from ..interfaces.i_compound_column import ICompoundColumn  # noqa: E402
from .column import Column  # noqa: E402 — after class definitions to avoid circular


def _expand_compound(c: ICompoundColumn) -> list:
    """Expand a CompoundColumn contribution into N synthesized per-cell
    Column instances. The model + handler are shared via adapter shims
    so downstream consumers (RowManager, executor, MvcTreeModel,
    persistence) keep speaking single-cell Column / IColumnModel."""
    specs = c.model.field_specs()
    expanded = []
    for idx, spec in enumerate(specs):
        model_adapter = _CompoundFieldAdapter(
            col_id=spec.field_id,
            col_name=spec.col_name,
            default_value=spec.default_value,
            compound_model=c.model,
            field_id=spec.field_id,
            compound_base_id=c.model.base_id,
            is_owner=(idx == 0),
        )
        handler_adapter = _CompoundFieldHandlerAdapter(
            compound_handler=c.handler,
            compound_model=c.model,
            field_id=spec.field_id,
            is_owner=(idx == 0),
            priority=c.handler.priority,
            # Owner-only so the executor's topic aggregation opens each
            # compound mailbox once. The ack traits are NOT mirrored
            # here — they delegate to the compound handler (see above).
            wait_for_topics=(list(c.handler.wait_for_topics or []) if idx == 0 else []),
        )
        view = c.view.cell_view_for_field(spec.field_id)
        expanded.append(
            Column(
                # Every field cell reports the COMPOUND's unit identity, so
                # unit-level maps (the ack-wait grid) key the compound by
                # base_id, never by a field id like "magnet_on".
                id=c.model.base_id,
                model=model_adapter,
                view=view,
                handler=handler_adapter,
            )
        )
    return expanded
