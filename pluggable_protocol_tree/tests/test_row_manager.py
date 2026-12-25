# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for RowManager structure, selection, clipboard, iteration, slicing."""

# Third-party imports.
import pandas as pd
import pytest

# Microdrop package imports.
from pluggable_protocol_tree.builtins.duration_column import make_duration_column
from pluggable_protocol_tree.builtins.id_column import make_id_column
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.builtins.type_column import make_type_column
from pluggable_protocol_tree.models.column import BaseColumnModel, Column
from pluggable_protocol_tree.models.row import BaseRow, GroupRow
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.views.columns.readonly_label import (
    ReadOnlyLabelColumnView,
)


@pytest.fixture
def columns():
    return [
        make_type_column(),
        make_id_column(),
        make_name_column(),
        make_duration_column(),
    ]


@pytest.fixture
def manager(columns):
    return RowManager(columns=columns)


# --- construction ---


def test_row_manager_has_empty_root_on_construction(manager):
    assert manager.root is not None
    assert isinstance(manager.root, GroupRow)
    assert manager.root.children == []


def test_row_manager_builds_step_and_group_subclasses(manager):
    assert manager.step_type is not None
    assert manager.group_type is not None
    # Dynamic subclasses should carry the duration trait from the column
    step = manager.step_type()
    assert step.duration_s == 1.0


# --- add_step / add_group ---


def test_add_step_at_root(manager):
    path = manager.add_step()
    assert path == (0,)
    assert len(manager.root.children) == 1


def test_add_group_at_root(manager):
    path = manager.add_group(name="Wash")
    assert path == (0,)
    assert manager.root.children[0].name == "Wash"


def test_add_step_inside_group(manager):
    gpath = manager.add_group(name="Wash")
    spath = manager.add_step(parent_path=gpath)
    assert spath == (0, 0)
    g = manager.root.children[0]
    assert len(g.children) == 1


def test_add_step_with_values(manager):
    path = manager.add_step(values={"duration_s": 3.5, "name": "DropOn"})
    row = manager.get_row(path)
    assert row.duration_s == 3.5
    assert row.name == "DropOn"


# --- remove ---


def test_remove_single_row(manager):
    manager.add_step()
    p = manager.add_step()
    manager.remove([p])
    assert len(manager.root.children) == 1


def test_remove_group_removes_children(manager):
    gpath = manager.add_group()
    manager.add_step(parent_path=gpath)
    manager.add_step(parent_path=gpath)
    manager.remove([gpath])
    assert manager.root.children == []


# --- move ---


def test_move_reorders_within_parent(manager):
    a = manager.add_step(values={"name": "A"})
    manager.add_step(values={"name": "B"})
    manager.move([a], target_parent_path=(), target_index=2)  # move A after B
    names = [r.name for r in manager.root.children]
    assert names == ["B", "A"]


def test_move_reparents_into_group(manager):
    g = manager.add_group()
    s = manager.add_step(values={"name": "S"})
    manager.move([s], target_parent_path=g, target_index=0)
    new_group = manager.root.children[0]
    assert len(new_group.children) == 1
    assert new_group.children[0].name == "S"


# --- fold into group (#518) ---


def _names(rows):
    return [r.name for r in rows]


def test_fold_contiguous_wraps_selection_in_new_group(manager):
    for n in ["A", "B", "C", "D", "E"]:
        manager.add_step(values={"name": n})
    group_path = manager.fold_into_group([(1,), (2,), (3,)], name="G")
    assert group_path == (1,)
    assert _names(manager.root.children) == ["A", "G", "E"]
    group = manager.get_row((1,))
    assert isinstance(group, GroupRow)
    assert _names(group.children) == ["B", "C", "D"]


def test_fold_preserves_row_identity(manager):
    for n in ["A", "B", "C"]:
        manager.add_step(values={"name": n})
    b_uuid = manager.get_row((1,)).uuid
    manager.fold_into_group([(1,), (2,)])
    # B is re-parented, not rebuilt: same uuid survives (capture recordings,
    # fluorescence live-tracking depend on this).
    assert manager.get_row((1, 0)).uuid == b_uuid


def test_fold_non_contiguous_closes_ranks(manager):
    for n in ["A", "B", "C", "D"]:
        manager.add_step(values={"name": n})
    manager.fold_into_group([(0,), (2,)], name="G")
    assert _names(manager.root.children) == ["G", "B", "D"]
    assert _names(manager.get_row((0,)).children) == ["A", "C"]


def test_fold_includes_selected_group_with_its_children(manager):
    for n in ["A", "B", "C", "D"]:
        manager.add_step(values={"name": n})
    manager.fold_into_group([(1,), (2,)], name="Inner")  # [A, Inner(B,C), D]
    manager.fold_into_group([(1,), (2,)], name="Outer")  # [A, Outer(Inner,D)]
    assert _names(manager.root.children) == ["A", "Outer"]
    outer = manager.get_row((1,))
    assert _names(outer.children) == ["Inner", "D"]
    assert _names(manager.get_row((1, 0)).children) == ["B", "C"]


def test_fold_rejects_multi_parent_and_empty(manager):
    for n in ["A", "B", "C"]:
        manager.add_step(values={"name": n})
    manager.fold_into_group([(1,), (2,)], name="G")  # [A, G(B,C)]
    # A is at the root, (1, 0) is inside G — different parents.
    assert manager.fold_into_group([(0,), (1, 0)]) is None
    assert manager.fold_into_group([]) is None
    assert not manager.can_fold_into_group([(0,), (1, 0)])
    assert not manager.can_fold_into_group([])
    assert manager.can_fold_into_group([(0,)])


# --- selection ---


def test_select_set_replaces_selection(manager):
    a = manager.add_step()
    b = manager.add_step()
    manager.select([a])
    manager.select([b], mode="set")
    assert manager.selection == [b]


def test_select_add_appends(manager):
    a = manager.add_step()
    b = manager.add_step()
    manager.select([a])
    manager.select([b], mode="add")
    assert manager.selection == [a, b]


def test_select_range_fills_between(manager):
    paths = [manager.add_step() for _ in range(5)]
    manager.select([paths[1], paths[3]], mode="range")
    # Range selects all top-level siblings between the two
    assert manager.selection == [paths[1], paths[2], paths[3]]


def test_select_accepts_nested_paths(manager):
    """Regression: the selection trait must accept variable-length path
    tuples. Originally declared as Tuple(Int) which validated as a
    one-element tuple and rejected nested rows like (0, 2)."""
    g = manager.add_group()
    s = manager.add_step(parent_path=g)  # path == (0, 0)
    manager.select([s])
    assert manager.selection == [(0, 0)]


def test_selected_rows_returns_row_objects(manager):
    a = manager.add_step(values={"name": "A"})
    b = manager.add_step(values={"name": "B"})
    manager.select([a, b])
    names = [r.name for r in manager.selected_rows()]
    assert names == ["A", "B"]


# --- uuid lookup ---


def test_get_row_by_uuid_returns_row(manager):
    p = manager.add_step()
    row = manager.get_row(p)
    assert manager.get_row_by_uuid(row.uuid) is row


def test_get_row_by_uuid_none_for_unknown(manager):
    assert manager.get_row_by_uuid("does-not-exist") is None


def test_get_row_by_uuid_searches_nested(manager):
    g = manager.add_group()
    s = manager.add_step(parent_path=g)
    row = manager.get_row(s)
    assert manager.get_row_by_uuid(row.uuid) is row


# --- clipboard ---


def test_copy_paste_round_trip_preserves_names(manager):
    a = manager.add_step(values={"name": "A", "duration_s": 2.0})
    manager.select([a])
    # Use an in-memory clipboard surrogate so tests don't depend on a
    # running QApplication — RowManager exposes a serialize_selection
    # helper that returns the payload, and paste_from_json accepts it.
    payload = manager._serialize_selection()
    assert payload["rows"][0][manager._field_index("name")] == "A"

    manager._paste_from_payload(payload, target_path=None)
    assert len(manager.root.children) == 2
    assert manager.root.children[1].name == "A"


def test_copy_paste_regenerates_uuids(manager):
    a = manager.add_step()
    original_uuid = manager.get_row(a).uuid
    manager.select([a])
    payload = manager._serialize_selection()
    manager._paste_from_payload(payload, target_path=None)
    pasted = manager.root.children[1]
    assert pasted.uuid != original_uuid


def test_cut_removes_originals(manager):
    a = manager.add_step(values={"name": "A"})
    manager.add_step(values={"name": "B"})
    manager.select([a])
    payload = manager._serialize_selection()
    manager.remove([a])  # cut = copy + remove; here we drive manually
    assert [r.name for r in manager.root.children] == ["B"]
    manager._paste_from_payload(payload, target_path=None)
    assert [r.name for r in manager.root.children] == ["B", "A"]


def test_copy_paste_includes_children_of_groups(manager):
    g = manager.add_group(name="G")
    manager.add_step(parent_path=g, values={"name": "Inner"})
    manager.select([g])
    payload = manager._serialize_selection()
    manager._paste_from_payload(payload, target_path=None)
    copied_group = manager.root.children[1]
    assert copied_group.name == "G"
    assert len(copied_group.children) == 1
    assert copied_group.children[0].name == "Inner"


def test_copy_paste_keeps_the_loop_control_of_nested_steps(manager):
    g = manager.add_group(name="G")
    manager.add_step(parent_path=g, values={"repeat_duration_controls": True})
    manager.add_step(parent_path=g)
    manager.select([g])

    payload = manager._serialize_selection()
    manager._paste_from_payload(payload, target_path=None)

    pasted = manager.root.children[1].children
    assert [row.repeat_duration_controls for row in pasted] == [True, False]


def test_paste_accepts_a_payload_without_row_flags(manager):
    a = manager.add_step(values={"repeat_duration_controls": True})
    manager.select([a])
    payload = manager._serialize_selection()
    del payload["row_flags"]

    manager._paste_from_payload(payload, target_path=None)

    assert manager.root.children[1].repeat_duration_controls is False


# --- iter_execution_steps ---


def test_iter_execution_flat_protocol(manager):
    manager.add_step(values={"name": "A"})
    manager.add_step(values={"name": "B"})
    names = [r.name for r in manager.iter_execution_steps()]
    assert names == ["A", "B"]


def test_iter_execution_flattens_groups(manager):
    g = manager.add_group(name="G")
    manager.add_step(parent_path=g, values={"name": "A"})
    manager.add_step(parent_path=g, values={"name": "B"})
    manager.add_step(values={"name": "C"})
    names = [r.name for r in manager.iter_execution_steps()]
    assert names == ["A", "B", "C"]


def test_iter_execution_expands_repetitions(manager):
    """Until PPT-1 integrates the repetitions column, the default
    repetitions value is 1. The iter_execution_steps loop reads a
    `repetitions` attribute if present, defaulting to 1."""
    manager.add_step(values={"name": "A"})
    s = manager.add_step(values={"name": "B"})
    # Simulate the repetitions column by assigning the attribute dynamically
    # (real repetitions column lands alongside this method — see comment in
    # RowManager.iter_execution_steps for the contract).
    setattr(manager.get_row(s), "repetitions", 3)
    names = [r.name for r in manager.iter_execution_steps()]
    # A once, B three times (in order)
    assert names == ["A", "B", "B", "B"]


def test_iter_execution_group_repetitions_expand(manager):
    g = manager.add_group(name="G")
    manager.add_step(parent_path=g, values={"name": "A"})
    manager.add_step(parent_path=g, values={"name": "B"})
    setattr(manager.get_row(g), "repetitions", 2)
    names = [r.name for r in manager.iter_execution_steps()]
    assert names == ["A", "B", "A", "B"]


# --- scoped execution ("Run Selected Steps", issue #558) ---


@pytest.fixture
def nested_manager(manager):
    """Root: [A, Wash(reps=3){B, C}, D]."""
    manager.add_step(values={"name": "A"})
    g = manager.add_group(name="Wash")
    setattr(manager.get_row(g), "repetitions", 3)
    manager.add_step(parent_path=g, values={"name": "B"})
    manager.add_step(parent_path=g, values={"name": "C"})
    manager.add_step(values={"name": "D"})
    return manager


def test_run_scope_roots_drops_descendants_of_selected_rows(nested_manager):
    # Selecting the group AND a child inside it: the child is already covered.
    roots = nested_manager.run_scope_roots([(1,), (1, 0)])
    assert roots == [(1,)]


def test_run_scope_roots_sorts_into_tree_order(nested_manager):
    assert nested_manager.run_scope_roots([(2,), (0,), (1, 1)]) == [(0,), (1, 1), (2,)]


def test_run_scope_roots_skips_stale_paths(nested_manager):
    # (9,) never existed; it must not raise, just drop out.
    assert nested_manager.run_scope_roots([(0,), (9,)]) == [(0,)]


def test_scoped_run_ignores_ancestor_repetitions(nested_manager):
    """A step selected inside a 3x group runs ONCE — ancestors outside the
    selection contribute no repetitions (issue #558)."""
    names = [r.name for r in nested_manager.iter_execution_steps([(1, 0)])]
    assert names == ["B"]


def test_scoped_run_honors_the_selected_rows_own_repetitions(nested_manager):
    setattr(nested_manager.get_row((0,)), "repetitions", 4)
    names = [r.name for r in nested_manager.iter_execution_steps([(0,)])]
    assert names == ["A"] * 4


def test_scoped_run_on_a_group_honors_that_groups_repetitions(nested_manager):
    """Selecting the group itself re-introduces its own repeat loop."""
    names = [r.name for r in nested_manager.iter_execution_steps([(1,)])]
    assert names == ["B", "C"] * 3


def test_scoped_run_covers_non_contiguous_selection_in_tree_order(nested_manager):
    names = [r.name for r in nested_manager.iter_execution_steps([(2,), (0,)])]
    assert names == ["A", "D"]


def test_scoped_run_reports_rep_chain_relative_to_the_selection(nested_manager):
    """The selected group is the outermost repeating scope, so it appears in
    the chain; nothing above it does."""
    chains = [chain for _row, chain in nested_manager.iter_execution_frames([(1,)])]
    assert chains[0] == (("Wash", 1, 3),)
    assert chains[-1] == (("Wash", 3, 3),)


def test_empty_scope_yields_no_frames(nested_manager):
    """An empty list is a real empty scope — distinct from None, which means
    'run the whole protocol'."""
    assert list(nested_manager.iter_execution_frames([])) == []
    assert len(list(nested_manager.iter_execution_frames(None))) == 8


def test_scope_of_an_empty_group_yields_no_frames(manager):
    """Normalizes to a root, but expands to nothing — this is the case the
    tree's menu-entry guard has to catch."""
    g = manager.add_group(name="Empty")
    assert manager.run_scope_roots([g]) == [g]
    assert list(manager.iter_execution_frames([g])) == []


# --- slicing ---


def test_table_is_dataframe_indexed_by_path(manager):
    manager.add_step(values={"name": "A", "duration_s": 2.0})
    manager.add_step(values={"name": "B", "duration_s": 3.0})
    df = manager.table
    assert isinstance(df, pd.DataFrame)
    assert list(df.index) == [(0,), (1,)]
    assert "name" in df.columns
    assert "duration_s" in df.columns


def test_table_values_correct(manager):
    manager.add_step(values={"name": "X", "duration_s": 4.5})
    df = manager.table
    # Use iloc to avoid pandas' (label,) tuple-vs-2-arg ambiguity on .loc
    assert df.iloc[0]["name"] == "X"
    assert df.iloc[0]["duration_s"] == 4.5


def test_cols_subset(manager):
    manager.add_step(values={"name": "A", "duration_s": 1.0})
    manager.add_step(values={"name": "B", "duration_s": 2.0})
    df = manager.cols(["duration_s"])
    assert list(df.columns) == ["duration_s"]
    assert df.shape == (2, 1)


def test_rows_slice(manager):
    for i in range(5):
        manager.add_step(values={"name": f"S{i}"})
    df = manager.rows(slice(1, 3))
    assert df.shape[0] == 2
    assert df.iloc[0]["name"] == "S1"


def test_rows_predicate(manager):
    manager.add_step(values={"name": "A", "duration_s": 1.0})
    manager.add_step(values={"name": "B", "duration_s": 5.0})
    df = manager.rows(lambda r: r["duration_s"] > 3.0)
    assert df.shape[0] == 1
    assert df.iloc[0]["name"] == "B"


def test_slice_combines_rows_and_cols(manager):
    manager.add_step(values={"name": "A", "duration_s": 1.0})
    manager.add_step(values={"name": "B", "duration_s": 2.0})
    df = manager.slice(rows=slice(0, 1), cols=["name"])
    assert df.shape == (1, 1)
    assert df.iloc[0]["name"] == "A"


# --- bulk write ---


def test_set_value_single(manager):
    p = manager.add_step()
    manager.set_value(p, "name", "Updated")
    assert manager.get_row(p).name == "Updated"


def test_set_values_bulk(manager):
    a = manager.add_step()
    b = manager.add_step()
    manager.set_values([a, b], "duration_s", 4.2)
    assert manager.get_row(a).duration_s == 4.2
    assert manager.get_row(b).duration_s == 4.2


def test_set_values_skips_locked_rows(manager):
    """Bulk Set must not write what the per-cell editor would refuse:
    rows where the column is locked (issue #541) are skipped."""
    a = manager.add_step()
    b = manager.add_step()
    manager.get_row(b).lock_column("duration_s", owner="test", reason="held")
    manager.set_values([a, b], "duration_s", 4.2)
    assert manager.get_row(a).duration_s == 4.2
    assert manager.get_row(b).duration_s != 4.2


def test_apply_runs_callable_per_row(manager):
    a = manager.add_step(values={"duration_s": 1.0})
    b = manager.add_step(values={"duration_s": 2.0})
    manager.apply([a, b], lambda r: setattr(r, "duration_s", r.duration_s * 10))
    assert manager.get_row(a).duration_s == 10.0
    assert manager.get_row(b).duration_s == 20.0


# --- iter_execution_frames (rep context surface) ---


def test_frames_step_no_reps_yields_empty_chain(manager):
    manager.add_step(values={"name": "A"})
    frames = list(manager.iter_execution_frames())
    assert len(frames) == 1
    row, chain = frames[0]
    assert row.name == "A"
    assert chain == ()


def test_frames_step_with_reps_carries_self_in_chain(manager):
    s = manager.add_step(values={"name": "A"})
    setattr(manager.get_row(s), "repetitions", 3)
    frames = list(manager.iter_execution_frames())
    assert [c for _r, c in frames] == [
        (("A", 1, 3),),
        (("A", 2, 3),),
        (("A", 3, 3),),
    ]


def test_frames_group_reps_propagate_to_child_chain(manager):
    g = manager.add_group(name="Wash")
    manager.add_step(parent_path=g, values={"name": "A"})
    manager.add_step(parent_path=g, values={"name": "B"})
    setattr(manager.get_row(g), "repetitions", 2)
    frames = list(manager.iter_execution_frames())
    names = [r.name for r, _c in frames]
    chains = [c for _r, c in frames]
    assert names == ["A", "B", "A", "B"]
    # Each child carries the group's rep context (outermost-first).
    assert chains == [
        (("Wash", 1, 2),),
        (("Wash", 1, 2),),
        (("Wash", 2, 2),),
        (("Wash", 2, 2),),
    ]


def test_frames_nested_group_reps_compose(manager):
    outer = manager.add_group(name="Outer")
    inner = manager.add_group(parent_path=outer, name="Inner")
    manager.add_step(parent_path=inner, values={"name": "S"})
    setattr(manager.get_row(outer), "repetitions", 2)
    setattr(manager.get_row(inner), "repetitions", 3)
    chains = [c for _r, c in manager.iter_execution_frames()]
    # 2 outer × 3 inner = 6 yields. Outer first, inner second.
    assert chains == [
        (("Outer", 1, 2), ("Inner", 1, 3)),
        (("Outer", 1, 2), ("Inner", 2, 3)),
        (("Outer", 1, 2), ("Inner", 3, 3)),
        (("Outer", 2, 2), ("Inner", 1, 3)),
        (("Outer", 2, 2), ("Inner", 2, 3)),
        (("Outer", 2, 2), ("Inner", 3, 3)),
    ]


def test_frames_singleton_group_reps_excluded_from_chain(manager):
    """Groups with reps==1 don't appear in the chain — chain represents
    *active repetition context*, not group nesting."""
    g = manager.add_group(name="Plain")
    manager.add_step(parent_path=g, values={"name": "A"})
    chains = [c for _r, c in manager.iter_execution_frames()]
    assert chains == [()]


def test_iter_execution_steps_still_works_via_delegation(manager):
    """Backward compat: iter_execution_steps must still yield plain rows."""
    g = manager.add_group(name="G")
    manager.add_step(parent_path=g, values={"name": "A"})
    setattr(manager.get_row(g), "repetitions", 2)
    names = [r.name for r in manager.iter_execution_steps()]
    assert names == ["A", "A"]


# --- PPT-3: protocol_metadata ---


def test_protocol_metadata_defaults_empty(manager):
    assert manager.protocol_metadata == {}


def test_protocol_metadata_holds_arbitrary_payload(manager):
    manager.protocol_metadata["electrode_to_channel"] = {"e00": 0, "e01": 1}
    manager.protocol_metadata["someone_elses_key"] = [1, 2, 3]
    assert manager.protocol_metadata["electrode_to_channel"] == {"e00": 0, "e01": 1}
    assert manager.protocol_metadata["someone_elses_key"] == [1, 2, 3]


# --- repeat_duration_controls internal flag (route-reps split) ---


def test_base_row_has_repeat_duration_controls_flag_default_false():
    from pluggable_protocol_tree.models.row import GroupRow

    assert BaseRow().repeat_duration_controls is False
    assert GroupRow().repeat_duration_controls is False


def test_repeat_duration_controls_is_a_declared_bool_trait():
    from traits.api import Bool

    trait = BaseRow.class_traits().get("repeat_duration_controls")
    assert trait is not None, "trait not declared on BaseRow"
    assert isinstance(trait.trait_type, Bool)
    # round-trip still works
    r = BaseRow()
    r.repeat_duration_controls = True
    assert r.repeat_duration_controls is True


# --- seed_default_step_if_empty (issue #424: default step when no protocol) ---


def _seed_test_manager():
    from pluggable_protocol_tree.builtins.name_column import make_name_column
    from pluggable_protocol_tree.builtins.type_column import make_type_column
    from pluggable_protocol_tree.models.row_manager import RowManager

    return RowManager(columns=[make_type_column(), make_name_column()])


def test_seed_default_step_seeds_one_step_when_empty():
    rm = _seed_test_manager()
    assert rm.root.children == []
    assert rm.seed_default_step_if_empty() is True
    assert len(rm.root.children) == 1
    assert rm.root.children[0].row_type == "step"


def test_seed_default_step_is_noop_when_nonempty():
    rm = _seed_test_manager()
    rm.add_step(values={"name": "existing"})
    assert rm.seed_default_step_if_empty() is False
    assert len(rm.root.children) == 1
    assert rm.root.children[0].name == "existing"


# --- run-scope column usage ---


def _usage_manager():
    """Root: [A, Wash(reps=2){B, C}] with a "flu" column only A has a value
    for."""
    flu = Column(
        model=BaseColumnModel(col_id="flu", col_name="Fluorescence"),
        view=ReadOnlyLabelColumnView(),
    )
    rm = RowManager(
        columns=[
            make_type_column(),
            make_id_column(),
            make_name_column(),
            make_duration_column(),
            flu,
        ]
    )
    rm.add_step(values={"name": "A", "flu": ["fam"]})
    wash = rm.add_group(name="Wash")
    setattr(rm.get_row(wash), "repetitions", 2)
    rm.add_step(parent_path=wash, values={"name": "B"})
    rm.add_step(parent_path=wash, values={"name": "C"})

    return rm


def test_iter_run_rows_yields_each_step_once_without_repetitions():
    rm = _usage_manager()
    assert [row.name for row in rm.iter_run_rows()] == ["A", "B", "C"]
    assert [row.name for row in rm.iter_run_rows([(1,)])] == ["B", "C"]


def test_iter_column_values_follows_the_run_scope():
    rm = _usage_manager()
    flu = rm.columns[-1]
    assert list(rm.iter_column_values(flu)) == [["fam"], None, None]
    assert list(rm.iter_column_values(flu, [(1,)])) == [None, None]


def test_unused_column_ids_whole_protocol_counts_a_value_in_any_step():
    rm = _usage_manager()
    assert "flu" not in rm.unused_column_ids()
    assert "duration_s" not in rm.unused_column_ids()


def test_unused_column_ids_narrowed_scope_ignores_steps_outside_it():
    rm = _usage_manager()
    assert "flu" in rm.unused_column_ids([(1,)])
    assert "flu" not in rm.unused_column_ids([(0,)])


def test_unused_column_ids_empty_scope_uses_no_column():
    rm = _usage_manager()
    assert rm.unused_column_ids([]) == [column.id for column in rm.columns]
