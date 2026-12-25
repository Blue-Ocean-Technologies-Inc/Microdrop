# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for which steps a pre-flight context covers."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.preflight import context as context_module


@pytest.mark.parametrize(
    "protocol_repeats, covered", [(1, [(1,), (2,)]), (2, [(0,), (1,), (2,)])]
)
def test_steps_before_the_start_are_covered_when_a_later_pass_runs_them(
    monkeypatch, protocol_repeats, covered
):
    monkeypatch.setattr(context_module, "_disabled_channel_facts", dict)
    monkeypatch.setattr(context_module, "_folder_facts", dict)
    manager = RowManager(columns=[make_name_column()])

    for name in ("A", "B", "C"):
        manager.add_step(values={"name": name})

    context = context_module.build_preflight_context(
        manager,
        SimpleNamespace(electrode_neighbours={}),
        SimpleNamespace(
            protocol_tree_ack_times={},
            protocol_tree_column_names={},
            suppress_unused_column_hooks_information=False,
        ),
        run_paths=None,
        preview_mode=False,
        start_path=(1,),
        protocol_repeats=protocol_repeats,
    )

    assert [step["path"] for step in context.run_steps()] == covered
