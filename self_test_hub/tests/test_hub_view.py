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
from traitsui.api import Group, UItem, VGroup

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


def _names(view):
    """The trait names of a view's items, from the view's model down, e.g.
    ``outputs.plots``; a Label has none. TraitsUI keeps an item's owner path
    in ``object``, apart from its ``name``."""
    return [
        f"{item.object}.{item.name}".removeprefix("object.")
        for item in _items(view.content)
        if item.name
    ]


def _has_trait(model, name):
    *owners, trait_name = name.split(".")
    owner = reduce(getattr, owners, model)

    return owner.trait(trait_name) is not None


def test_the_view_without_slots_fits_the_base_model():
    model = BaseSelfTestHubModel(provider=FakeSelfTestProvider())

    names = _names(build_self_tests_view())

    assert "outputs.display_markdown" in names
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

    names = _names(view)

    assert names[:7] == [
        "rows",
        "device_parameter",
        "run_selected_button",
        "run_all_button",
        "abort_button",
        "device_button",
        "preflight",
    ]
    assert names[-1] == "device_footer"


def test_each_view_has_its_own_items():
    first = list(_items(build_self_tests_view().content))
    second = list(_items(build_self_tests_view().content))

    assert not {id(item) for item in first} & {id(item) for item in second}
