# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Base classes + composite for compound columns. Mirrors the structure
of models/column.py for single-cell columns. See spec section 2."""

# Third-party imports.
from PySide6.QtCore import Signal

# Enthought library imports.
from traits.api import (
    Bool,
    Dict,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Str,
    observe,
    provides,
)

# Local imports.
from ..interfaces.i_column import IColumnView
from ..interfaces.i_compound_column import (
    ICompoundColumn,
    ICompoundColumnHandler,
    ICompoundColumnModel,
    ICompoundColumnView,
)


@provides(ICompoundColumnModel)
class BaseCompoundColumnModel(HasTraits):
    base_id = Str(desc="Logical compound name; persistence discriminator.")

    def field_specs(self) -> list:
        return []

    def trait_for_field(self, field_id):
        raise NotImplementedError(
            f"{type(self).__name__}.trait_for_field({field_id!r}) must be overridden"
        )

    def get_value(self, row, field_id):
        return getattr(row, field_id, None)

    def set_value(self, row, field_id, value):
        setattr(row, field_id, value)
        return True

    def serialize(self, field_id, value):
        return value

    def deserialize(self, field_id, raw):
        return raw


@provides(ICompoundColumnView)
class BaseCompoundColumnView(HasTraits):
    """Subclass and override cell_view_for_field, OR use DictCompoundColumnView
    for a static field_id --> view dict."""

    def cell_view_for_field(self, field_id) -> IColumnView:
        raise NotImplementedError


class DictCompoundColumnView(BaseCompoundColumnView):
    """Cell views indexed by field_id. Raises KeyError for unknown fields."""

    cell_views = Dict(Str, Instance(IColumnView))

    def cell_view_for_field(self, field_id):
        return self.cell_views[field_id]


@provides(ICompoundColumnHandler)
class BaseCompoundColumnHandler(HasTraits):
    priority = Int(50)
    wait_for_topics = List(Str)
    #: Same contract as BaseColumnHandler.default_ack_time_s — the
    #: compound seeds the ack-wait grid once, under its model's base_id.
    default_ack_time_s = Float(0.0)
    #: Same contract as BaseColumnHandler.ack_time_s. The dock pane's
    #: push reaches this object through the field adapters' DelegatesTo
    #: (see _compound_adapters), so on_step's self.ack_time_s read here
    #: always sees the current grid value.
    ack_time_s = Float(0.0)

    model = Instance(ICompoundColumnModel)

    # Repaint-request signal, same contract as BaseColumnHandler: the
    # tree model wires the EXPANDED field cells, and their adapters
    # forward the assignment here, so a compound handler can ask for a
    # repaint when an external dependency changes (Force-column style).
    column_changed_signal = Instance(Signal)
    trigger_column_change_when_wired = Bool(False)

    def _ack_time_s_default(self):
        return self.default_ack_time_s

    @observe("column_changed_signal")
    def _on_column_changed_signal_changed(self, event):
        # Mirror of BaseColumnHandler: replay a repaint that fired
        # before the signal was wired.
        if event.old is None and event.new and self.trigger_column_change_when_wired:
            self.column_changed_signal.emit()

    def on_interact(self, row, model, field_id, value):
        return model.set_value(row, field_id, value)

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

    def preflight_checks(self, context):
        """Same contract as BaseColumnHandler.preflight_checks: this
        compound column's pre-flight checks. Default: no checks."""
        return []


@provides(ICompoundColumn)
class CompoundColumn(HasTraits):
    """Composite. Auto-substitutes BaseCompoundColumnHandler if the
    handler kwarg is omitted; auto-wires handler.model = model on
    construction AND on handler reassignment."""

    model = Instance(ICompoundColumnModel)
    view = Instance(ICompoundColumnView)
    handler = Instance(ICompoundColumnHandler)

    #: Unit identity, mirroring Column.id: the compound is ONE unit, so
    #: it (and every field cell synthesized from it) reports base_id.
    id = Str()

    def _id_default(self):
        return self.model.base_id

    def traits_init(self):
        if self.handler is None:
            self.handler = BaseCompoundColumnHandler()
        # _wire_handler will run via the observe decorator when handler is
        # assigned; but on first construction the trait change may already
        # have fired before post_init=True activates, so call explicitly:
        self._wire_handler(None)

    @observe("handler", post_init=True)
    def _wire_handler(self, event):
        if self.handler is not None and self.model is not None:
            self.handler.model = self.model
