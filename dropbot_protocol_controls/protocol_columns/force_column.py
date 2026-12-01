# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Force column — derived per-step force display in mN/m (read-only).

Force is never stored on rows or persisted to JSON. It is computed on
demand (in get_value) from the row's voltage trait and the model's cached
calibration (pF/mm^2), so painting a cell never touches Redis. The cache is
read from the app globals once when the column is built, then follows each
CALIBRATION_DATA payload.

Both inputs change independently, so two reactive paths repaint the
column:
- voltage edits: the view declares ``depends_on_row_traits = ["voltage"]``
  and MvcTreeModel emits a focused per-cell dataChanged.
- calibration changes: ForceColumnHandler listens for CALIBRATION_DATA,
  updates the cache and emits column_changed_signal, which MvcTreeModel
  turns into a column-wide repaint.
"""

# Standard library imports.
import json

# Third-party imports.
import dramatiq
from redis.exceptions import RedisError

# Enthought library imports.
from traits.api import Float, Instance, Str, Union, provides
from traits.api import List as TraitList

# Microdrop package imports.
from device_viewer.consts import FILLER_CAPACITANCE_KEY, LIQUID_CAPACITANCE_KEY
from dropbot_protocol_controls.consts import CALIBRATION_LISTENER_ACTOR_NAME
from pluggable_protocol_tree.models.column import (
    BaseColumnHandler,
    BaseColumnModel,
    Column,
)
from pluggable_protocol_tree.views.columns.readonly_label import (
    ReadOnlyLabelColumnView,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    basic_listener_actor_routine,
    generate_class_method_dramatiq_listener_actor,
)
from microdrop_utils.force_math_helpers import force_for_step
from microdrop_utils.i_dramatiq_controller_base import IDramatiqControllerBase

# Local imports.
from ..consts import PKG_name
from ..services.force_math import (
    current_full_electrode_capacitance_per_unit_area,
    full_electrode_capacitance_per_unit_area,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ForceColumnModel(BaseColumnModel):
    """Read-only derived column. Row trait is a placeholder; values are
    computed in get_value and never persisted."""

    #: Latest calibration in pF/mm^2 (liquid minus filler), None until both
    #: are measured. Cached so get_value, which every paint calls, never
    #: reads Redis; ForceColumnHandler keeps it current.
    capacitance_per_unit_area = Union(None, Float)

    def traits_init(self):
        # The calibration may have been published before this column was
        # built, so start from what the app globals hold now.
        try:
            self.capacitance_per_unit_area = (
                current_full_electrode_capacitance_per_unit_area()
            )

        except RedisError as error:
            logger.warning(f"Force column starts without a calibration: {error}")

    def trait_for_row(self):
        # Required by build_row_type; never read — get_value computes
        # from the cached calibration + row.voltage.
        return Float(0.0)

    def get_value(self, row):
        if self.capacitance_per_unit_area is None:
            return None

        return force_for_step(float(row.voltage), self.capacitance_per_unit_area)

    def serialize(self, value):
        return None

    def deserialize(self, raw):
        # The trait Float(0.0) rejects None; persistence calls
        # setattr(row, 'force', deserialize(raw)) unconditionally. Return
        # a valid Float placeholder — the value is meaningless (get_value
        # always recomputes from the cached calibration + row.voltage)
        # but it must satisfy the trait validator.
        return 0.0


class ForceColumnView(ReadOnlyLabelColumnView):
    renders_on_group = False
    hidden_by_default = False

    # MvcTreeModel reads this to emit a focused per-cell dataChanged
    # when the row's voltage changes. Declared on the view (not the
    # model) so the wiring code lives next to display concerns. The
    # calibration-driven repaint is handled separately by
    # ForceColumnHandler's column_changed_signal.
    depends_on_row_traits = TraitList(Str, value=["voltage"])

    def format_display(self, value, row):
        return f"{value:.2f}" if value is not None else ""


@provides(IDramatiqControllerBase)
class ForceColumnHandler(BaseColumnHandler):
    """Force-column handler that follows calibration changes.

    Subscribes (as a dramatiq listener) to CALIBRATION_DATA, stores the
    payload's calibration on the model, then asks the tree model to repaint
    the column by emitting the column_changed_signal MvcTreeModel wires in.
    """

    ###################################################################################
    # IDramatiqControllerBase Interface
    ###################################################################################

    dramatiq_listener_actor = Instance(dramatiq.Actor)
    name = f"{PKG_name}_force_column"

    def traits_init(self):
        logger.info("Starting Protocol Tree Force Column Handler Listener")
        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=CALIBRATION_LISTENER_ACTOR_NAME,
            class_method=self.listener_actor_routine,
        )

    def listener_actor_routine(self, message, topic):
        return basic_listener_actor_routine(self, message, topic)

    def _on_calibration_data_triggered(self, message):
        # Dispatched by basic_listener_actor_routine for the CALIBRATION_DATA
        # topic ("ui/calibration_data").
        calibration = json.loads(message)
        self.model.capacitance_per_unit_area = full_electrode_capacitance_per_unit_area(
            calibration.get(LIQUID_CAPACITANCE_KEY),
            calibration.get(FILLER_CAPACITANCE_KEY),
        )

        if self.column_changed_signal is not None:
            self.column_changed_signal.emit()
        else:
            # Signal not wired yet (the tree model builds after the column);
            # defer the repaint until
            # _wire_column_handlers_with_column_changed_signal assigns the
            # signal. See BaseColumnHandler._on_column_changed_signal_changed.
            self.trigger_column_change_when_wired = True


def make_force_column():
    return Column(
        model=ForceColumnModel(
            col_id="force",
            col_name="Force (mN/m)",
            default_value=0.0,
        ),
        view=ForceColumnView(),
        handler=ForceColumnHandler(),
    )
