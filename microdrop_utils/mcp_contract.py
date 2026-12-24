# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The contract a plugin uses to contribute MCP tools.

A tool is a function ``fn(ctx, args)`` decorated with ``mcp_tool``: the
decorator builds its ``ToolDefinition`` and tags the function with it. A
plugin contributes the definitions of its tool modules to the ``MCP_TOOLS``
extension point::

    mcp_tools = List(contributes_to=MCP_TOOLS)

    def _mcp_tools_default(self):
        return collect_tool_definitions(my_tools_module)

The MCP plugin declares the extension point and serves the tools; without it
loaded the contribution is never read, so a plugin can contribute
unconditionally. ``ctx`` provides ``IToolContext``.

Kept Qt-free and free of plugin imports so any plugin can import it.
"""

# Standard library imports.
import inspect
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

# Third-party imports.
from pydantic import BaseModel, ConfigDict

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    Callable,
    Dict,
    Enum,
    HasTraits,
    Instance,
    Interface,
    Str,
    Subclass,
    Tuple,
    Union,
)

#: Envisage extension point the MCP plugin serves contributed tools from. The
#: host refuses a contribution whose name it reserves, that is marked always
#: allowed, that replaces a host tool with a lower safety tier or a different
#: job group, or whose name is contributed more than once; an invalid
#: contribution is logged and skipped.
MCP_TOOLS = "mcp_server.tools"

#: Safety tiers, least to most powerful: reads, edits that drive no
#: hardware, and live control of the instrument.
TIER_READONLY = "readonly"
TIER_AUTHOR = "author"
TIER_LIVE = "live"
TIERS = (TIER_READONLY, TIER_AUTHOR, TIER_LIVE)

#: Privilege rank of each tier: a tier allows every tool of its rank or
#: below.
TIER_RANK = {tier: rank for rank, tier in enumerate(TIERS)}

#: Capability a tool lists in ``requires``: the live MicroDrop GUI.
REQUIRES_GUI = "gui"

#: Seconds ``IToolContext.run_on_gui`` waits by default; a handler with its own
#: deadline passes ``min(GUI_CALL_TIMEOUT_S, remaining)``.
GUI_CALL_TIMEOUT_S = 10.0

#: Job group shared by tools that operate on the Image Viewer.
JOB_GROUP_IMAGE_VIEWER = "image_viewer"

#: Confinement policies for ``IToolPaths.confine_path``.
PATH_KIND_DEVICE_SVG = "device_svg"
PATH_KIND_PROTOCOL_SAVE = "protocol_save"
PATH_KIND_EXPERIMENT = "experiment"

#: Annotations a tool advertises when it declares none of its own.
TIER_HINTS = {
    TIER_READONLY: {"readOnlyHint": True, "destructiveHint": False},
    TIER_AUTHOR: {"readOnlyHint": False, "destructiveHint": False},
    TIER_LIVE: {"readOnlyHint": False, "destructiveHint": True},
}

#: Attribute ``mcp_tool`` sets on the function it decorates.
TOOL_DEFINITION_ATTRIBUTE = "mcp_tool_definition"

#: Tool names clients see: lower snake case.
TOOL_NAME_PATTERN = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")


def tier_allows(current, required):
    """Whether safety tier ``current`` allows a tool of tier ``required``.

    Raises ValueError for an unknown tier.
    """
    for tier in (current, required):
        if tier not in TIER_RANK:
            raise ValueError(f"Unknown MCP safety tier {tier!r}")

    return TIER_RANK[current] >= TIER_RANK[required]


class CallCancelled(Exception):
    """Raised by ``ICallControl.raise_if_cancelled`` once cancellation of the
    call was asked; a handler lets it propagate, or catches it to clean up
    and re-raises."""


class WorkNotStopped(Exception):
    """Raised by a tool handler when the work it launched was told to stop,
    after a cancellation or a timeout, but was not confirmed stopped by the
    stop deadline and may still be running. The call then ends as an error,
    not as cancelled."""


@dataclass
class ImageToolResult:
    """A handler result served as JSON ``metadata`` plus MCP image content."""

    metadata: dict
    data_base64: str
    mime_type: str = "image/png"


def image_tool_result(metadata, image=None):
    """Wrap metadata and extract the rendered image's base64 data in place.

    Use metadata as the image when none is supplied. Keep the MIME type in
    the source mapping and include it in the result.
    """
    image = metadata if image is None else image
    mime_type = image["mime_type"]
    data_base64 = image.pop("data_base64")

    return ImageToolResult(
        metadata=metadata,
        data_base64=data_base64,
        mime_type=mime_type,
    )


@dataclass
class StructuredToolResult:
    """A handler result served as JSON text and as ``structuredContent``."""

    data: dict


class ToolArgs(BaseModel):
    """Base of every tool's arguments: unknown arguments are errors."""

    model_config = ConfigDict(extra="forbid")


class NoArgs(ToolArgs):
    """The arguments of a tool that takes none."""


class ToolDefinition(HasTraits):
    """An MCP tool as ``mcp_tool`` declared it."""

    name = Str()
    tier = Enum(*TIERS)

    #: Capabilities the tool needs to run (the MCP plugin's ``REQUIRES_*``).
    requires = Tuple()

    #: Pydantic model the arguments are validated with.
    args_model = Subclass(BaseModel)

    #: Run the handler on the Qt GUI thread.
    on_gui = Bool(False)

    #: Allowed in every safety tier (like an emergency halt); only for the
    #: host's own tools, a contribution marked so is refused.
    always_allowed = Bool(False)

    #: MCP tool annotations (``readOnlyHint`` ...).
    annotations = Dict()

    #: Return the handler's result as is, without the result envelope.
    raw_result = Bool(False)

    #: ``handler(ctx, args)``.
    handler = Callable()

    #: ``cancel(ctx)`` stops the tool's running work through its own stop
    #: mechanism; None when it has none (cancellation is then cooperative).
    cancel = Callable()

    #: Whether the tool may run as a background job; never for the live tier.
    jobs_allowed = Bool(False)

    #: At most one job of a group runs at once, and a normal call of a tool
    #: in the group is refused while one does; "" for no group.
    job_group = Str()

    #: The description clients are given.
    description = Str()


def mcp_tool(
    name,
    *,
    tier=TIER_READONLY,
    args=NoArgs,
    requires=(),
    on_gui=False,
    annotations=None,
    raw_result=False,
    description=None,
    cancel=None,
    jobs_allowed=False,
    job_group="",
):
    """Declare the decorated ``fn(ctx, args)`` an MCP tool.

    ``description`` is served verbatim; without it the cleaned docstring is.
    ``cancel(ctx)`` is called once when a running call is cancelled.
    ``jobs_allowed`` lets the tool run as a background job, which a
    live-tier tool never may. Tools sharing a ``job_group`` drive the same
    part of the app: one job of the group runs at a time.

    Raises ValueError for a name that is not lower snake case, an unknown
    tier, a live-tier tool allowing jobs, or a job group without jobs.
    """
    if not TOOL_NAME_PATTERN.fullmatch(name or ""):
        raise ValueError(f"MCP tool name {name!r} is not lower snake case")

    if tier not in TIERS:
        raise ValueError(f"MCP tool {name!r} has unknown tier {tier!r}")

    if jobs_allowed and tier == TIER_LIVE:
        raise ValueError(
            f"MCP tool {name!r} needs the live tier and cannot run as a job"
        )

    if job_group and not jobs_allowed:
        raise ValueError(
            f"MCP tool {name!r} has job group {job_group!r} but does not allow jobs"
        )

    def decorate(fn):
        definition = ToolDefinition(
            name=name,
            tier=tier,
            requires=tuple(requires),
            args_model=args,
            on_gui=on_gui,
            annotations=dict(TIER_HINTS[tier] if annotations is None else annotations),
            raw_result=raw_result,
            handler=fn,
            cancel=cancel,
            jobs_allowed=jobs_allowed,
            job_group=job_group,
            description=(
                inspect.cleandoc(fn.__doc__ or "")
                if description is None
                else description
            ),
        )
        setattr(fn, TOOL_DEFINITION_ATTRIBUTE, definition)

        return fn

    return decorate


def collect_tool_definitions(module_or_namespace):
    """The tool definitions tagged in ``module_or_namespace``, in definition
    order.

    A module yields only the tools defined in it, not ones it imported; a
    mapping or any other object yields every tagged value it holds.
    """
    if isinstance(module_or_namespace, ModuleType):
        module_name = module_or_namespace.__name__
        values = [
            value
            for value in vars(module_or_namespace).values()
            if getattr(value, "__module__", None) == module_name
        ]
    elif isinstance(module_or_namespace, Mapping):
        values = list(module_or_namespace.values())
    else:
        values = list(vars(module_or_namespace).values())

    definitions = []

    for value in values:
        definition = getattr(value, TOOL_DEFINITION_ATTRIBUTE, None)

        if isinstance(definition, ToolDefinition) and definition not in definitions:
            definitions.append(definition)

    return definitions


class ICallControl(Interface):
    """Progress reporting and cooperative cancellation of one tool call."""

    #: Whether cancellation of this call was asked.
    cancelled = Bool()

    def raise_if_cancelled(self):
        """Raise ``CallCancelled`` once cancellation of this call was asked;
        a handler calls it between units of work."""

    def report(self, fraction=None, message=""):
        """Record progress: ``fraction`` done (0-1, or None when unknown)
        and a short ``message``."""

    def arm_stop(self, stop):
        """Arm a zero-argument stop callable or disarm it with None.

        Wait for any running stop before disarming.
        """

    def run_armed_stop(self):
        """Run the armed stop if present and return whether one ran.

        Run it on the caller's thread and let its exception propagate. The
        stop stays armed, so another call runs it again.
        """


class IToolBus(Interface):
    """Message bus and app-globals access of the tool handlers."""

    #: Whether live protocol edits go through ``publish`` (the out-of-process
    #: server) instead of the protocol tree publishers.
    use_direct_protocol_publish = Bool(False)

    def read_global(self, key, default=None):
        """Read an app-globals value or return the default on absence or error.

        The value is decoded from the bus: the strings "True" and "False"
        become booleans and other non-JSON text is returned as a string.
        """

    def get_disabled_channels(self):
        """Return ``(user_disabled, hardware_disabled, union)`` as sorted int
        lists."""

    def publish(self, topic, message):
        """Publish the message on the topic through the configured bus."""

    def request_and_wait(
        self,
        *,
        request_topic,
        request_payload,
        reply_topics,
        predicate=None,
        timeout_s=5.0,
    ):
        """Publish a request and block the caller until a matching reply.

        Register the waiter before publishing, so a fast reply is not missed.
        ``reply_topics`` is a topic string or an iterable of topics.

        ``predicate(event)`` accepts or rejects each event on those topics;
        None accepts any. It runs on the bus listener thread, and one that
        raises counts as no match.

        Return the matching event: ``.topic``, and ``.payload`` decoded from
        the bus, where the strings "True" and "False" become booleans and other
        non-JSON text stays a string. Raise TimeoutError when none matches
        within ``timeout_s``.
        """


class IToolPaths(Interface):
    """Filesystem policy for the paths a client supplies."""

    def confine_path(self, path, kind, label=None):
        """Resolve a path strictly inside a root allowed for its kind.

        Allow device SVGs under the devices, bundled templates, or experiments
        roots and protocol output under the protocols or experiments roots.
        Allow experiment paths only under the experiments root.

        Return None for an omitted device SVG or protocol output path; an
        experiment path is required. Raise ValueError for a path outside its
        allowed roots or an unknown ``kind``.

        ``label`` is the argument name the error gives. It defaults to
        "svg_path" for device SVGs and "save_path" for protocol output; pass
        it for experiment paths ("image_path", "experiment_id").
        """


class IToolContext(Interface):
    """What a tool handler receives as ``ctx``; the MCP plugin provides it."""

    #: The running Envisage application.
    application = Any()

    #: The running call's ``ICallControl``.
    call_control = Instance(ICallControl)

    #: The message bus and the state read through it.
    bus = Instance(IToolBus)

    #: Confinement of client-supplied paths.
    paths = Instance(IToolPaths)

    #: The experiments root the tools are confined to, or None for the
    #: default one.
    experiments_root = Union(None, Str, Instance(Path))

    def run_on_gui(self, fn, timeout_s=None):
        """Run ``fn()`` on the Qt GUI thread and return its result or raise its error.

        Run it inline when already on the GUI thread, without a time limit.
        Otherwise run it in a copy of the caller's ``contextvars`` context, so
        it sees the caller's ``call_control``, and block for up to
        ``timeout_s`` (``GUI_CALL_TIMEOUT_S`` when None).

        Raise TimeoutError on expiry: a callable still queued never runs, but
        one already running keeps running. Raise RuntimeError when the host
        runs without a GUI; a tool that needs it lists ``REQUIRES_GUI`` in
        ``requires``.
        """
