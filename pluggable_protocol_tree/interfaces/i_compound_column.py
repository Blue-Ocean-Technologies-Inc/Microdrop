# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Interfaces for the compound column framework.

A compound column contributes N coupled cells that share one model +
one handler. Parallel to IColumn (does NOT extend it). Tree assembly
expands a compound contribution into N synthesized per-cell Column
instances at runtime; downstream consumers (RowManager, executor,
persistence, MvcTreeModel) keep speaking Column / IColumnModel.
"""

# Standard library imports.
from typing import NamedTuple

# Third-party imports.
from PySide6.QtCore import Signal

# Enthought library imports.
from traits.api import Bool, Float, Instance, Int, Interface, List, Str


class FieldSpec(NamedTuple):
    """One field of a compound column."""

    field_id: str  # row attribute name AND col_id of the rendered cell
    col_name: str  # column header label
    default_value: object  # applied at row construction


class ICompoundColumnModel(Interface):
    """Model owning N coupled fields. Each field becomes a row trait
    AND a visible cell. The handler sees all field values."""

    base_id = Str(
        desc="Logical name for the compound — appears in JSON "
        "as 'compound_id' on each field's column entry."
    )

    def field_specs(self):
        """Returns ordered list[FieldSpec] of fields this compound contributes."""

    def trait_for_field(self, field_id):
        """Return the Traits TraitType for the given field. Same role as
        IColumnModel.trait_for_row but per-field."""

    def get_value(self, row, field_id): ...
    def set_value(self, row, field_id, value): ...
    def serialize(self, field_id, value): ...
    def deserialize(self, field_id, raw): ...


class ICompoundColumnView(Interface):
    """N per-cell views, one per field."""

    def cell_view_for_field(self, field_id):
        """Return the IColumnView for the given field."""


class ICompoundColumnHandler(Interface):
    """Five execution hooks (same as IColumnHandler) plus field-aware
    on_interact. The expanded field-cell adapters share this handler's
    ack traits and forward the repaint-signal wiring to it, so the
    IColumnHandler contract holds compound-wide."""

    priority = Int(50)
    wait_for_topics = List(Str)
    # Same contract as IColumnHandler.default_ack_time_s; the compound
    # seeds the ack-wait grid once, under its base_id.
    default_ack_time_s = Float(0.0)
    # Same contract as IColumnHandler.ack_time_s — the dock pane's grid
    # push reaches this object through the field adapters.
    ack_time_s = Float(0.0)

    model = Instance(ICompoundColumnModel, desc="Wired by CompoundColumn.traits_init.")

    column_changed_signal = Instance(
        Signal,
        desc="Same contract as IColumnHandler: emit to ask the "
        "tree model to repaint. Wired through the field-cell adapters.",
    )
    trigger_column_change_when_wired = Bool(False)

    def on_interact(self, row, model, field_id, value):
        """Default: model.set_value(row, field_id, value)."""

    def on_protocol_start(self, ctx):
        pass

    def on_group_start(self, row, ctx):
        """Same contract as IColumnHandler.on_group_start."""

    def on_group_end(self, row, ctx):
        """Same contract as IColumnHandler.on_group_end."""

    def on_pre_step(self, row, ctx):
        pass

    def on_step(self, row, ctx):
        pass

    def on_post_step(self, row, ctx):
        pass

    def on_protocol_end(self, ctx):
        pass

    def preflight_checks(self, context):
        """Same contract as IColumnHandler.preflight_checks, run once per
        compound column (not once per field cell)."""


class ICompoundColumn(Interface):
    """Composition of model + view + handler."""

    model = Instance(ICompoundColumnModel)
    view = Instance(ICompoundColumnView)
    handler = Instance(ICompoundColumnHandler)

    id = Str(
        desc="Identity of the compound UNIT, mirroring IColumn.id. "
        "Defaults to the model's base_id; the expanded field "
        "cells report the same value."
    )
