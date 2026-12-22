# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the MCP tool contract a plugin contributes tools with."""

# Standard library imports.
import json
import subprocess
import sys
import types
from pathlib import Path

# Third-party imports.
import pytest

# Microdrop utils imports.
from microdrop_utils.mcp_contract import (
    MCP_TOOLS,
    REQUIRES_GUI,
    TIER_AUTHOR,
    TIER_HINTS,
    TIER_LIVE,
    TIER_RANK,
    TIER_READONLY,
    TOOL_DEFINITION_ATTRIBUTE,
    CallCancelled,
    ICallControl,
    ImageToolResult,
    IToolBus,
    IToolContext,
    IToolPaths,
    NoArgs,
    StructuredToolResult,
    ToolArgs,
    ToolDefinition,
    collect_tool_definitions,
    image_tool_result,
    mcp_tool,
    tier_allows,
)

#: The repository root: every top-level package in it but microdrop_utils
#: is a plugin package the contract must not import.
REPO_ROOT = Path(__file__).resolve().parents[2]

#: Top-level modules whose presence means Qt was imported.
QT_MODULES = ("PySide6", "PySide2", "PyQt5", "PyQt6", "shiboken6", "pyface.qt")


class _Point(ToolArgs):
    x: int = 0


def test_extension_point_and_tier_values_match_the_mcp_plugin():
    assert MCP_TOOLS == "mcp_server.tools"
    assert (TIER_READONLY, TIER_AUTHOR, TIER_LIVE) == ("readonly", "author", "live")


def test_requires_gui_matches_the_mcp_plugin():
    assert REQUIRES_GUI == "gui"


def test_tier_rank_orders_readonly_below_author_below_live():
    assert TIER_RANK[TIER_READONLY] < TIER_RANK[TIER_AUTHOR] < TIER_RANK[TIER_LIVE]


@pytest.mark.parametrize(
    "current, required, allowed",
    [
        (TIER_READONLY, TIER_READONLY, True),
        (TIER_READONLY, TIER_AUTHOR, False),
        (TIER_READONLY, TIER_LIVE, False),
        (TIER_AUTHOR, TIER_READONLY, True),
        (TIER_AUTHOR, TIER_AUTHOR, True),
        (TIER_AUTHOR, TIER_LIVE, False),
        (TIER_LIVE, TIER_READONLY, True),
        (TIER_LIVE, TIER_AUTHOR, True),
        (TIER_LIVE, TIER_LIVE, True),
    ],
)
def test_tier_allows_tools_of_its_rank_or_below(current, required, allowed):
    assert tier_allows(current, required) is allowed


@pytest.mark.parametrize("current, required", [("admin", TIER_LIVE), (TIER_LIVE, "")])
def test_tier_allows_refuses_an_unknown_tier(current, required):
    with pytest.raises(ValueError, match="Unknown MCP safety tier"):
        tier_allows(current, required)


def test_call_cancelled_is_an_exception_a_handler_can_catch():
    with pytest.raises(CallCancelled):
        raise CallCancelled("stopped")

    assert issubclass(CallCancelled, Exception)


def test_result_wrappers_hold_their_fields():
    image = ImageToolResult(metadata={"w": 2}, data_base64="AAAA")
    structured = StructuredToolResult(data={"rows": []})

    assert (image.metadata, image.data_base64, image.mime_type) == (
        {"w": 2},
        "AAAA",
        "image/png",
    )
    assert ImageToolResult({}, "", "image/jpeg").mime_type == "image/jpeg"
    assert structured.data == {"rows": []}


def test_image_tool_result_extracts_inline_image_data_from_metadata():
    metadata = {"w": 2, "data_base64": "AAAA", "mime_type": "image/png"}

    result = image_tool_result(metadata)

    assert result == ImageToolResult(metadata, "AAAA")
    assert result.metadata is metadata
    assert metadata == {"w": 2, "mime_type": "image/png"}


def test_image_tool_result_extracts_separate_image_data():
    image = {"data_base64": "AAAA", "mime_type": "image/jpeg"}
    metadata = {"w": 2, "preview": image}

    result = image_tool_result(metadata, image)

    assert result == ImageToolResult(metadata, "AAAA", "image/jpeg")
    assert result.metadata is metadata
    assert metadata == {"w": 2, "preview": {"mime_type": "image/jpeg"}}
    assert image == {"mime_type": "image/jpeg"}


@pytest.mark.parametrize(
    "image",
    [
        {"w": 2, "data_base64": "AAAA"},
        {"w": 2, "mime_type": "image/png"},
    ],
)
def test_image_tool_result_leaves_a_malformed_image_unchanged(image):
    original = dict(image)

    with pytest.raises(KeyError):
        image_tool_result(image)

    assert image == original


@pytest.mark.parametrize(
    "name, interface",
    [("call_control", ICallControl), ("bus", IToolBus), ("paths", IToolPaths)],
)
def test_tool_context_reaches_each_responsibility(name, interface):
    assert IToolContext.class_traits()[name].trait_type.klass is interface


@pytest.mark.parametrize(
    "interface, names",
    [
        (
            IToolBus,
            ("read_global", "get_disabled_channels", "publish", "request_and_wait"),
        ),
        (IToolPaths, ("confine_path",)),
    ],
)
def test_tool_operations_live_on_their_interface(interface, names):
    for name in names:
        assert callable(getattr(interface, name))


def test_direct_protocol_publish_is_a_bus_setting():
    assert "use_direct_protocol_publish" in IToolBus.class_trait_names()


def test_mcp_tool_builds_and_tags_a_definition():
    def cancel(ctx):
        pass

    @mcp_tool(
        "move_point",
        tier=TIER_AUTHOR,
        args=_Point,
        requires=("gui",),
        on_gui=True,
        cancel=cancel,
        jobs_allowed=True,
        job_group="points",
    )
    def move_point(ctx, args):
        """Move the point.

        Indented detail."""

    definition = getattr(move_point, TOOL_DEFINITION_ATTRIBUTE)

    assert isinstance(definition, ToolDefinition)
    assert definition.name == "move_point"
    assert definition.tier == TIER_AUTHOR
    assert definition.requires == ("gui",)
    assert definition.args_model is _Point
    assert definition.on_gui is True
    assert definition.handler is move_point
    assert definition.cancel is cancel
    assert definition.jobs_allowed is True
    assert definition.job_group == "points"
    assert definition.annotations == TIER_HINTS[TIER_AUTHOR]
    assert definition.description == "Move the point.\n\nIndented detail."


def test_mcp_tool_defaults_and_explicit_description():
    @mcp_tool("read_state", description="Served verbatim.")
    def read_state(ctx, args):
        """Not served."""

    definition = getattr(read_state, TOOL_DEFINITION_ATTRIBUTE)

    assert definition.tier == TIER_READONLY
    assert definition.args_model is NoArgs
    assert definition.cancel is None
    assert definition.raw_result is False
    assert definition.description == "Served verbatim."


def test_mcp_tool_annotations_are_a_copy():
    annotations = {"readOnlyHint": True}

    @mcp_tool("annotated", annotations=annotations)
    def annotated(ctx, args):
        pass

    definition = getattr(annotated, TOOL_DEFINITION_ATTRIBUTE)
    definition.annotations["extra"] = True

    assert annotations == {"readOnlyHint": True}
    assert TIER_HINTS[TIER_READONLY] == {"readOnlyHint": True, "destructiveHint": False}


@pytest.mark.parametrize(
    "name", ["", "Move", "moveTool", "move-tool", "_move", "move_", "1move", "a__b"]
)
def test_mcp_tool_refuses_names_that_are_not_lower_snake_case(name):
    with pytest.raises(ValueError, match="snake case"):
        mcp_tool(name)


def test_mcp_tool_refuses_an_unknown_tier():
    with pytest.raises(ValueError, match="unknown tier"):
        mcp_tool("tool", tier="admin")


def test_live_tier_tool_cannot_allow_jobs():
    with pytest.raises(ValueError, match="live tier"):
        mcp_tool("halt", tier=TIER_LIVE, jobs_allowed=True)


def test_job_group_needs_jobs_allowed():
    with pytest.raises(ValueError, match="job group"):
        mcp_tool("grouped", job_group="points")


def test_no_args_refuses_unknown_arguments():
    with pytest.raises(ValueError):
        NoArgs.model_validate({"unexpected": 1})


def test_collect_tool_definitions_of_a_module_in_definition_order():
    module = types.ModuleType("fake_tools")

    def make(name):
        def fn(ctx, args):
            pass

        fn.__module__ = "fake_tools"

        return mcp_tool(name)(fn)

    def imported(ctx, args):
        pass

    module.second = make("second")
    module.first = make("first")
    module.imported = mcp_tool("imported")(imported)
    module.untagged = lambda: None
    module.untagged.__module__ = "fake_tools"

    names = [definition.name for definition in collect_tool_definitions(module)]

    assert names == ["second", "first"]


def test_collect_tool_definitions_of_a_mapping_or_namespace():
    @mcp_tool("one")
    def one(ctx, args):
        pass

    @mcp_tool("two")
    def two(ctx, args):
        pass

    from_mapping = collect_tool_definitions({"b": two, "a": one, "again": two})
    from_namespace = collect_tool_definitions(types.SimpleNamespace(a=one, b=two))

    assert [definition.name for definition in from_mapping] == ["two", "one"]
    assert [definition.name for definition in from_namespace] == ["one", "two"]


def test_contract_imports_no_qt_and_no_plugin_package():
    plugin_packages = sorted(
        path.name
        for path in REPO_ROOT.iterdir()
        if (path / "__init__.py").is_file() and path.name != "microdrop_utils"
    )
    script = (
        "import json, sys\n"
        "import microdrop_utils.mcp_contract\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    loaded = set(json.loads(result.stdout.strip().splitlines()[-1]))
    top_level = {name.split(".")[0] for name in loaded}

    assert plugin_packages
    assert not [name for name in QT_MODULES if name in loaded]
    assert not top_level & set(plugin_packages)
