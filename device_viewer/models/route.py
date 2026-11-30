# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
from collections import Counter

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Dict,
    Enum,
    Event,
    HasTraits,
    Instance,
    List,
    Property,
    Range,
    Str,
    observe,
)

# Microdrop utils imports.
from microdrop_utils.route_execution import PathExecutionService
from microdrop_utils.wide_path_geometry import IN_OUT, LEFT_RIGHT

# Local imports.
from ..consts import MAX_SLUG_WIDTH, STEP_PARAM_NAMES
from ..default_settings import ROUTE_COLOR_POOL
from .step_params_commit import StepParamsCommitMessage

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


# Abstract pathing object class
class Route(HasTraits):
    # Note that route should be able to be edited directly (i.e. layer.route = [1,2,3])
    # List of ids - ids can be anything! In this case they are most likely
    # strings or ints though
    route = List()

    def _route_default(self):
        return []

    def get_channel_from_id(self, id, channel_map):
        for key, value in channel_map.items():
            if id in value:
                return key
        return None

    def get_segments(self) -> list[tuple]:
        """Returns list of segments from current route"""
        return list(zip(self.route, self.route[1:]))

    def get_endpoints(self):
        """Returns a list of endpoints or the empty list"""
        if len(self.route) == 0:
            return []
        else:
            return [self.route[0], self.route[-1]]

    def is_loop(self) -> bool:
        """Return True if the path is a loop"""
        return len(self.route) >= 2 and self.route[0] == self.route[-1]

    def count_loops(self) -> int:
        """Count how many times a path loops"""
        return self.route.count(self.route[0]) - 1

    def get_name(self, channel_map: dict[int, list]) -> str:
        # channel_map is a map of channel id to list of electrode ids
        if len(self.route) == 0:
            return "Empty route"
        elif self.is_loop():
            loop_count = self.count_loops()
            start_channel = self.get_channel_from_id(self.route[0], channel_map)
            if loop_count > 1:
                return f"{loop_count}x loop @ {start_channel}"
            else:
                return f"Loop @ {start_channel}"
        else:
            start_channel = self.get_channel_from_id(self.route[0], channel_map)
            end_channel = self.get_channel_from_id(self.route[-1], channel_map)
            return f"Path: {start_channel} -> {end_channel}"

    @staticmethod
    def is_segment(from_a, to_a, from_b, to_b) -> bool:
        """Returns if segment a is equivalent to segment b (equal or equal reversed)"""
        return (from_a == from_b and to_a == to_b) or (
            from_a == to_b and to_a == from_b
        )

    def has_segment(self, from_id, to_id):
        """Checks if the route has a particular segment"""
        for i in range(len(self.route) - 1):
            if Route.is_segment(from_id, to_id, self.route[i], self.route[i + 1]):
                return True
        return False

    def can_add_segment(self, from_id, to_id) -> bool:
        """Returns if this path can accept a given segment"""
        # We can currently only add to the ends of routes
        if len(self.route) == 0:
            return True

        endpoints = self.get_endpoints()
        return to_id == endpoints[0] or from_id in self.route

    def can_merge(self, other: "Route") -> bool:
        """Returns if other can be merged with the current route"""
        self_endpoints = self.get_endpoints()
        other_endpoints = other.get_endpoints()
        return (
            self_endpoints[0] == other_endpoints[1]
            or self_endpoints[1] == other_endpoints[0]
        )

    def merge(self, other: "Route") -> list:
        """Merge with other route. Does this in place and does not modify
        the other route. Prioritizes putting other at end in ambigous
        cases. Assumes can_merge returns True"""
        if self.route[-1] == other.route[0]:
            return self.route + other.route[1:]
        elif self.route[0] == other.route[-1]:
            return other.route[:-1] + self.route

    def add_segment(self, from_id, to_id):
        """Adds segment to path"""
        # The order of these cases is *very* important! We prioritize
        # appending to end and in-direction, in that order!
        # Changing the order will add the segment in a technically valid
        # but strange place
        if len(self.route) == 0:  # Path is empty
            self.route.append(from_id)
            self.route.append(to_id)
        elif from_id == self.route[-1]:  # Append to end, in-direction
            self.route.append(to_id)
        elif to_id == self.route[0]:  # Append to start, in-direction
            self.route.insert(0, from_id)
        elif from_id == self.route[0]:  # Append to start, out-of-direction
            # We want it so that extending a path in the opposite direction
            # that its going still expands it, but in the right direction
            self.route.insert(0, to_id)
        else:
            # We're extending from the middle! We actually add 2 segments:
            # the segment and its reverse, and use it to extend every part
            # of the path that has from_id
            new_route = []
            for electrode_id in self.route:
                new_route.append(electrode_id)
                if electrode_id == from_id:
                    new_route.append(to_id)
                    new_route.append(from_id)

            self.route = new_route

    def can_remove(self, from_id, to_id) -> bool:
        """Returns true if the segment (from_id, to_id) can be removed"""
        return (from_id, to_id) in self.get_segments()

    def remove_segment(self, from_id, to_id) -> list[list]:
        """Returns a list of new routes (in no particular order) that
        result from removing a segment from a given path (and merging
        pieces). Object should be dereferenced afterwards"""
        if len(self.route) == 0:
            return [[]]

        new_routes = [[]]  # Where route pieces are stored

        # First, we partition the route into the deleted segment and routes in between
        # Example: Deleting segment (1,2) for route 0-1-2-3-1-2-4-0
        # new_routes: [[0,1],[2,3,1],[2,4,0]]
        # Note that the order and count of channels do not change, so the
        # first and last element being equal still indicates a loop
        for i in range(len(self.route) - 1):
            new_routes[-1].append(self.route[i])
            if Route.is_segment(
                from_id, to_id, self.route[i], self.route[i + 1]
            ):  # Check both ways from -> to, to -> from
                # Terminate current segment and create new one
                new_routes.append([])
        new_routes[-1].append(self.route[-1])  # Add final element

        # Now we do the merge phase. We'll merge (concatonate) new_routes A
        # and B on the following conditions:
        # 1. B is the closest mergable with A *after it* in the list (with loopbacks)
        #    - This is to try to preserve general order as best as possible
        # 2. The endpoint of A is the starting point of B
        # We keep trying to merge the merged routes until not possible, then output
        merge_flag = True
        while merge_flag:
            merge_flag = False
            for i in range(len(new_routes)):
                if len(new_routes[i]) == 0:
                    continue
                for offset in range(
                    len(new_routes) - 1
                ):  # Look for closest possible merge
                    j = (i + 1 + offset) % len(new_routes)  # Add offest and loop around
                    if len(new_routes[j]) == 0:
                        continue
                    if (
                        new_routes[i][-1] == new_routes[j][0]
                    ):  # If condition 2 is met, merge
                        new_routes[i] = new_routes[i] + new_routes[j][1:]
                        new_routes[
                            j
                        ] = []  # We cant delete anything since it would break our loops
                        merge_flag = True
                        break

        return list(
            filter(lambda route: len(route) > 1, new_routes)
        )  # Remove empty/singular routes

    def invert(self):
        self.route.reverse()

    def __repr__(self) -> str:
        return f"<Route path={self.route}>"


class RouteLayer(HasTraits):
    visible = Bool(True)

    # These traits are direct derivatives from a RouteLayerManager traits.
    # Do not modify from the Layer itself, only read
    is_selected = Bool(False)  # Needed to show selectedness in the TableEditor
    merge_in_progress = Bool(False)
    execution_disabled = Bool(
        False
    )  # True when protocol/step mode is running; disables Execute Path menu

    # Needs to be passed
    route = Instance(Route, Route())  # Actual route model
    color = Str("red")  # String that can be passed to QColor

    # set name based on channels for electrodes if needed for UI
    name = Str("")

    selected_for_run = Bool(True)

    #: Fired by the routes table's delete column; the owning manager removes
    #: the layer. Gives touchscreens a tap target in place of the Delete key.
    delete_requested = Event()

    def __repr__(self) -> str:
        return f"<RouteLayer route={self.route} name={self.name}>"


class RouteLayerManager(HasTraits):
    # ---------------- Model Traits -----------------------
    layers = List(RouteLayer, [])

    selected_layer = Instance(RouteLayer)

    layer_to_merge = Instance(RouteLayer)

    autoroute_layer = Instance(RouteLayer)

    message = Str

    mode = Enum("draw", "edit", "merge")

    # Event fired when user requests to execute a path from right-click menu.
    # The value is the RouteLayer to execute.
    execute_path_requested = Event(List(Instance(RouteLayer)))

    # Execution control buttons
    run_routes = Button(
        "play_circle"
    )  # button for running all routes where Run column is checked
    pause_btn = Button("pause")
    resume_btn = Button("resume")
    stop_btn = Button("stop")
    prev_phase_btn = Button("chevron_left")
    next_phase_btn = Button("chevron_right")

    # Execution state (driven by RouteExecutionService)
    is_executing = Bool(False)
    is_paused = Bool(False)
    phase_label = Str("")

    # path execution properties (mirror protocol grid step defaults)
    duration = Range(low=0.0, high=10000.0, value=1.0)
    trail_length = Range(low=1, high=10000, value=1)

    # Dynamic upper bound for trail_overlay: overlay cannot exceed trail_length - 1
    # because overlapping all electrodes would mean no movement between steps.
    max_trail_overlay = Property(observe="trail_length")
    trail_overlay = Range(low=0, high="max_trail_overlay")
    repetitions = Range(low=1, high=10000, value=1)
    repeat_duration = Range(low=0, high=10000, value=0)

    soft_start = Bool(False)
    soft_terminate = Bool(False)
    linear_repeats = Bool(False)

    # The slug shape (#682): extra lanes across the route on each side, read
    # as inside / outside of the turn — or screen left / right of travel when
    # ``lanes_in_out`` is off — and whether the slug keeps its orientation
    # through corners. A locked slug never turns, so it reads its lanes as
    # left / right regardless (the geometry enforces it; the sidebar shows
    # it), and ``recentre`` says whether it is centred on the route or kept
    # hung as it arrived when it moves across its own heading. With no
    # lanes the route is the plain trail it always was.
    lane_left = Range(low=0, high=20, value=0)
    lane_right = Range(low=0, high=20, value=0)

    #: Widest slug allowed, route electrode included — the preference,
    #: mirrored in by the main model. The lanes add up to one less.
    max_width = Range(low=1, high=21, value=MAX_SLUG_WIDTH)
    #: The lane sliders' length, and how far each may go given the other.
    max_lanes = Property(observe="max_width")
    max_lane_left = Property(observe="max_width, lane_right")
    max_lane_right = Property(observe="max_width, lane_left")
    lanes_in_out = Bool(True)
    rotation_lock = Bool(True)
    recentre = Bool(True)

    # True when linear_repeats is off AND no layer contains a loop route —
    # Repetitions / Repeat Duration are meaningless in that mode, so the
    # sidebar spinners are disabled and the values are pinned to 1 / 0.
    # Mirrored to DeviceViewMainModel.routes_repeats_frozen so the view's
    # `enabled_when` binding picks it up (nested paths don't re-evaluate).
    repeats_frozen = Property(observe="linear_repeats,layers.items.route.route.items")

    # -------- Step-params commit state --------
    # Empty dict means no step is currently selected — commit button disabled.
    _committed_params_baseline = Dict()

    # Internal flag to suspend the repetitions ↔ repeat_duration reset observers
    # during bulk writes (e.g. apply_execution_params).
    _suspend_repeat_exclusion = Bool(False)

    # Button for pushing current sidebar params to the selected protocol step.
    commit_to_step_btn = Button("sync_alt")

    # True iff a baseline is set AND current values diverge from it.
    # The main model folds this into `commit_button_state` for the view's
    # `enabled_when` / `visible_when`, which don't track nested paths.
    # Observes every setting the commit message carries, so a setting added
    # to the message re-evaluates the button without touching this list.
    commit_enabled = Property(
        Bool, observe=["_committed_params_baseline.items", *STEP_PARAM_NAMES]
    )

    def _get_commit_enabled(self):
        baseline = self._committed_params_baseline

        if not baseline:
            return False

        return self._current_params() != baseline

    def _current_params(self) -> dict:
        """The sidebar's settings as the selected step stores them — the
        commit message's own serialisation, so the dirty check and the
        commit cannot disagree on which settings count."""
        message = StepParamsCommitMessage(
            step_id="", **{name: getattr(self, name) for name in STEP_PARAM_NAMES}
        )

        return message.model_dump(exclude={"step_id"})

    def plan_arguments(self) -> dict:
        """The sidebar's settings as the plan builder's keyword arguments —
        the one place they are spelled out, for playback and the preview."""
        return {
            "duration": float(self.duration),
            "repetitions": int(self.repetitions),
            "repeat_duration": float(self.repeat_duration),
            "trail_length": int(self.trail_length),
            "trail_overlay": int(self.trail_overlay),
            "soft_start": bool(self.soft_start),
            "soft_terminate": bool(self.soft_terminate),
            "linear_repeats": bool(self.linear_repeats),
            "lane_left": int(self.lane_left),
            "lane_right": int(self.lane_right),
            "lane_frame": IN_OUT if self.lanes_in_out else LEFT_RIGHT,
            "rotation_lock": bool(self.rotation_lock),
            "recentre": bool(self.recentre),
        }

    def slug_footprint(self, route_ids, centroids, neighbours) -> set:
        """Every electrode the slug would actuate along ``route_ids`` with
        the current settings — the union of the plan's phases — for the
        live preview on the device. Empty for an empty route."""
        return self.slug_preview(route_ids, centroids, neighbours)[0]

    def slug_preview(self, route_ids, centroids, neighbours) -> tuple:
        """``(footprint, latest)`` for the live preview: every electrode the
        slug would actuate along ``route_ids``, and the electrodes of its
        most recent phase — where the slug sits at the route's end, before
        any ramp down. Both empty for an empty route.

        One plan serves both. It is built without the ramp down and linear
        repeats: they only repeat electrodes already in the footprint, and
        would leave the head row, not the slug, as the last phase.
        """
        if not route_ids:
            return set(), set()

        arguments = {
            **self.plan_arguments(),
            "soft_terminate": False,
            "linear_repeats": False,
        }
        plan = PathExecutionService.calculate_execution_plan_from_params(
            paths=[list(route_ids)],
            centroids=centroids,
            neighbours=neighbours,
            **arguments,
        )
        footprint = {
            electrode_id
            for item in plan
            for electrode_id in item["activated_electrodes"]
        }
        latest = set(plan[-1]["activated_electrodes"]) if plan else set()

        return footprint, latest

    def apply_execution_params(self, params: dict) -> None:
        """Apply params from the grid to the sidebar, then baseline them.

        The existing observers on `repetitions` / `repeat_duration` reset each
        other — we suppress them for the duration of the bulk write so the
        pulled values stick.
        """
        # Every setting the commit message carries, in its field order
        # (trail_length lands before the overlay it bounds). A key the step
        # lacks — the shape keys of steps saved before #682 — takes the
        # message's default, so no setting keeps the previous step's value.
        fields = StepParamsCommitMessage.model_fields
        values = {}

        for name in STEP_PARAM_NAMES:
            field = fields[name]
            value = (
                params[name] if field.is_required() else params.get(name, field.default)
            )
            values[name] = field.annotation(value)

        with self._suppress_repeat_exclusion():
            self.trait_set(**values)

        self.mark_params_committed()

    def mark_params_committed(self) -> None:
        """Snapshot current values as the committed baseline --> disables button."""
        self._committed_params_baseline = self._current_params()

    def clear_committed_baseline(self) -> None:
        """Clear baseline — e.g. when transitioning to free mode."""
        self._committed_params_baseline = {}

    def _suppress_repeat_exclusion(self):
        """Context manager that pauses the repetitions ↔ repeat_duration reset.

        `_route_repeats_changed` / `_route_repeat_duration_changed` observers
        check `_suspend_repeat_exclusion` and bail out while this is True.
        """
        mgr = self

        class _Ctx:
            def __enter__(self_inner):
                mgr._suspend_repeat_exclusion = True
                return self_inner

            def __exit__(self_inner, *exc):
                mgr._suspend_repeat_exclusion = False
                return False

        return _Ctx()

    def _get_max_lanes(self):
        return self.max_width - 1

    def _get_max_lane_left(self):
        return max(self.max_width - 1 - self.lane_right, 0)

    def _get_max_lane_right(self):
        return max(self.max_width - 1 - self.lane_left, 0)

    @observe("max_width, lane_left, lane_right")
    def _keep_lanes_within_width(self, event):
        """Trim the lanes to the width cap: the lane just changed gives way,
        or both from the right when the cap itself shrank. Covers steps
        loaded from a protocol as well as the sliders."""
        excess = self.lane_left + self.lane_right - (self.max_width - 1)

        if excess <= 0:
            return

        if event.name == "lane_left":
            self.lane_left -= excess
        elif event.name == "lane_right":
            self.lane_right -= excess
        else:
            trimmed = min(excess, self.lane_right)
            self.lane_right -= trimmed
            self.lane_left -= excess - trimmed

    def _get_max_trail_overlay(self):
        """Computed upper bound for trail_overlay, recalculated when
        trail_length changes."""
        return self.trail_length - 1

    def _get_repeats_frozen(self):
        if self.linear_repeats:
            return False
        return not any(layer.route.is_loop() for layer in self.layers)

    @observe("repeats_frozen")
    def _repeats_frozen_changed(self, event):
        """Reset Repetitions / Repeat Duration when the freeze kicks in.

        When Lin Reps goes off on a linear-only layer set, the two controls
        have no effect, so pin them to 1 / 0. The view disables the spinners
        for the duration via ``enabled_when="not routes_repeats_frozen"``.
        """
        if not self.repeats_frozen:
            return
        with self._suppress_repeat_exclusion():
            self.trait_set(repetitions=1, repeat_duration=0)

    # --------------------------- Model Helpers --------------------------

    @staticmethod
    def _least_used_color(color_counts: dict) -> str:
        return Counter(color_counts).most_common()[-1][0]

    def get_available_color(self, exclude=()):
        color_counts = {}
        color_pool = ROUTE_COLOR_POOL
        for color in color_pool + exclude:
            color_counts[color] = 0
        for layer in self.layers:
            if layer.color in color_counts.keys():
                color_counts[layer.color] += 1
        return self._least_used_color(color_counts)

    def replace_all_layers(self, routes: list[Route]):
        """Swap the full layer stack in ONE list assignment (a single
        layers-items notification, so the connection map repaints exactly
        once with the final stack). Colors come from the standard pool the
        same way sequential add_layer calls on an empty manager would pick
        them — callers applying protocol-side state use this so route
        colors are always the device viewer's own (selected/loop colors
        are applied at render time regardless of layer color)."""
        color_counts = {color: 0 for color in ROUTE_COLOR_POOL}
        new_layers = []
        for route in routes:
            color = self._least_used_color(color_counts)
            color_counts[color] += 1
            new_layers.append(RouteLayer(route=route, color=color))
        self.layers = new_layers

    def mirror_snapshot(self):
        """Return the layer stack as plain data — each route's electrode ids
        and color, in order — as another device viewer applies it with
        ``apply_mirror_snapshot``."""
        return [
            {"route": list(layer.route.route), "color": layer.color}
            for layer in self.layers
        ]

    def apply_mirror_snapshot(self, snapshot):
        """Replace the layer stack with ``snapshot``'s in one assignment,
        keeping the selected row's position when it still exists."""
        selected_index = (
            self.layers.index(self.selected_layer)
            if self.selected_layer in self.layers
            else None
        )

        new_layers = [
            RouteLayer(route=Route(route=list(layer["route"])), color=layer["color"])
            for layer in snapshot
        ]
        self.layers = new_layers

        if selected_index is not None and selected_index < len(new_layers):
            self.selected_layer = new_layers[selected_index]

    def replace_layer(self, old_route_layer: RouteLayer, new_routes: list[Route]):
        index = self.layers.index(old_route_layer)

        layers_to_add = []
        # Add in new routes in the same place the old route was, so a new
        # route is preselected
        for i in range(len(new_routes)):
            # Maintain color of old route for the case of 1 returned,
            # visual persistence
            if i == 0:
                layers_to_add.append(
                    RouteLayer(route=new_routes[i], color=old_route_layer.color)
                )
            else:
                new_colors = tuple([layer.color for layer in layers_to_add])
                layers_to_add.append(
                    RouteLayer(
                        route=new_routes[i],
                        color=self.get_available_color(exclude=new_colors),
                    )
                )

        self.layers[index : index + 1] = reversed(
            layers_to_add
        )  # Delete and replace in single operation for easy undo

        if index < len(self.layers):
            self.selected_layer = self.layers[index]

        return index

    def delete_layer(self, layer: RouteLayer):
        self.layers.remove(layer)

    def add_layer(self, route: Route, index=None, color=None):
        if color is None:
            color = self.get_available_color()
        if index is None:
            self.layers.append(RouteLayer(route=route, color=color))
        else:
            self.layers.insert(index, RouteLayer(route=route, color=color))

    def merge_layer(self, other_layer) -> bool:
        """Try to merge other_layer with layer_to_merge. Returns boolean
        indicating operation's success"""
        if self.layer_to_merge.route.can_merge(other_layer.route):
            new_route = Route(route=self.layer_to_merge.route.merge(other_layer.route))
            # This should set layer_to_merge to None (for consistency) and
            # mode to something else
            index = self.replace_layer(self.layer_to_merge, [new_route])
            self.layer_to_merge = self.layers[index]  # ...so set it back
            self.mode = "merge"
            self.delete_layer(other_layer)
            return True
        else:
            return False

    def clear_routes(self):
        self.layers.clear()
        self.selected_layer = None
        self.layer_to_merge = None
        self.mode = "draw"
        self.message = ""

    def get_route(self, index: int):
        if 0 <= index < len(self.layers):
            return self.layers[index].route
        else:
            return None

    def get_selected_route(self):
        if self.selected_layer:
            return self.selected_layer.route
        else:
            return None

    # --------------------- Observers ------------------------------
    @observe("layers.items")
    def _layers_items_changed(self, event):
        if (
            self.layer_to_merge is not None and self.layer_to_merge not in self.layers
        ):  # Clean up merge reference
            self.layer_to_merge = None
            self.mode = "edit"

        if self.selected_layer not in self.layers:  # Clean up selected reference
            if len(self.layers) == 0:
                self.selected_layer = None
                self.mode = "draw"  # Nothing to edit, so set to draw
            else:
                self.selected_layer = self.layers[-1]  # Set it to the last layer

    @observe("layers:items:delete_requested")
    def _layer_delete_requested(self, event):
        self.delete_layer(event.object)

    @observe("selected_layer")
    @observe("layers.items")
    def update_selected_layers(self, event):
        # Mark only the selected layer
        for layer in self.layers:
            layer.is_selected = layer is self.selected_layer

    @observe("layer_to_merge")
    @observe("layer_to_merge.name")
    def _layer_to_merge_changed(self, event):
        if event.name == "layer_to_merge":  # event.new is the layer
            for layer in self.layers:
                layer.merge_in_progress = event.new is not None
            if event.new:
                self.message = f"Route merging: {event.new.name}"
        elif event.name == "name":  # event.new is the new name
            self.message = f"Route merging: {event.new}"

    def _run_routes_fired(self, event):
        logger.info("Processing request to run all routes with Run column checked")
        routes_to_run = []
        for i, el in enumerate(self.layers):
            if el.selected_for_run:
                routes_to_run.append(el)

        self.execute_path_requested = routes_to_run

    # Only one of `repetitions` or `repeat_duration` drives loop execution at a
    # time. Editing one resets the other so the two controls stay mutually
    # exclusive in the UI and the execution plan sees a single source of truth.
    @observe("repetitions")
    def _route_repeats_changed(self, event):
        if self._suspend_repeat_exclusion:
            return
        self.repeat_duration = 0

    @observe("repeat_duration")
    def _route_repeat_duration_changed(self, event):
        if self._suspend_repeat_exclusion:
            return
        self.repetitions = 1
