# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The shared hub view: what it names exists on the base model, its slots
sit where a device expects them, and no two views share an item."""

# Standard library imports.
from functools import reduce

# Enthought library imports.
from traitsui.api import Group, HSplit, UItem, VGroup, VSplit

# Local imports.
from ..models.hub_model import BaseSelfTestHubModel
from ..views.hub_view import build_self_tests_view
from ..views.preflight_view import preflight_view
from .fake_provider import FakeSelfTestProvider


def _items(group):
    """Every item of ``group`` and its sub-groups, in order."""
    for child in group.content:
        if isinstance(child, Group):
            yield from _items(child)

        else:
            yield child


def _splits(group):
    """Every split of ``group`` and its sub-groups."""
    for child in group.content:
        if isinstance(child, Group):
            if child.layout == "split":
                yield child

            yield from _splits(child)


def _names(element):
    """The trait names of a view or group's items, from the model down, e.g.
    ``outputs.plots``; a Label has none. TraitsUI keeps an item's owner path
    in ``object``, apart from its ``name``."""
    group = element if isinstance(element, Group) else element.content

    return [
        f"{item.object}.{item.name}".removeprefix("object.")
        for item in _items(group)
        if item.name
    ]


def _has_trait(model, name):
    *owners, trait_name = name.split(".")
    owner = reduce(getattr, owners, model)

    return owner.trait(trait_name) is not None


def test_the_view_without_slots_fits_the_base_model():
    model = BaseSelfTestHubModel(provider=FakeSelfTestProvider())

    names = _names(build_self_tests_view())

    assert "shown_outputs.display_markdown" in names
    assert [name for name in names if not _has_trait(model, name)] == []


def test_a_misspelled_nested_item_does_not_fit_the_base_model():
    model = BaseSelfTestHubModel(provider=FakeSelfTestProvider())
    view = build_self_tests_view(footer=UItem("object.outputs.report_statsu"))

    names = _names(view)

    assert [name for name in names if not _has_trait(model, name)] == [
        "outputs.report_statsu"
    ]


def test_the_default_preflight_view_fits_the_base_preflight():
    model = BaseSelfTestHubModel(provider=FakeSelfTestProvider())

    names = _names(preflight_view)

    assert [name for name in names if not _has_trait(model.preflight, name)] == []


def test_the_slots_sit_between_the_shared_items():
    view = build_self_tests_view(
        parameters_group=VGroup(UItem("device_parameter")),
        run_buttons=[UItem("device_button")],
        footer=UItem("device_footer"),
    )

    assert _names(view)[:24] == [
        "summary",
        "progress",
        "step_text",
        "select_all_button",
        "deselect_all_button",
        "rows",
        "show_parameters",
        "device_parameter",
        "show_run_controls",
        "run_selected_button",
        "run_all_button",
        "abort_button",
        "device_button",
        "preflight",
        "show_results_options",
        "output_view",
        "outputs.report_status",
        "show_history",
        "history.delete_button",
        "history.report_button",
        "history.open_button",
        "history.rows",
        "show_footer",
        "device_footer",
    ]


def test_every_section_fits_the_base_model():
    model = BaseSelfTestHubModel(provider=FakeSelfTestProvider())
    view = build_self_tests_view(
        intro="How to run the tests",
        parameters_group=VGroup(UItem("run_id")),
        footer=UItem("run_id"),
    )

    names = _names(view)

    assert {"show_instructions", "show_parameters", "show_footer"} <= set(names)
    assert [name for name in names if not _has_trait(model, name)] == []


def test_an_empty_slot_has_no_section():
    for view in (
        build_self_tests_view(),
        build_self_tests_view(parameters_group=VGroup(), footer=VGroup()),
    ):
        names = _names(view)

        assert not {"show_instructions", "show_parameters", "show_footer"} & set(names)


def test_the_results_sit_right_of_the_tests_and_controls():
    view = build_self_tests_view(intro="How to run the tests")
    outer, left, results = _splits(view.content)
    tests, controls = left.content

    assert isinstance(outer, HSplit) and isinstance(left, VSplit)
    assert outer.content[0] is left and results in outer.content[1].content
    assert len({outer.id, left.id, results.id} - {""}) == 3
    assert _names(view)[:2] == ["show_instructions", "summary"]
    assert _names(tests) == ["select_all_button", "deselect_all_button", "rows"]
    assert "preflight" in _names(controls) and controls.scrollable
    assert _names(results) == ["shown_outputs.display_markdown", "shown_outputs.plots"]


def test_each_view_has_its_own_items():
    first = list(_items(build_self_tests_view().content))
    second = list(_items(build_self_tests_view().content))

    assert not {id(item) for item in first} & {id(item) for item in second}
