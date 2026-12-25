# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Which groups start and end at each execution frame of a run."""

# Microdrop package imports.
from pluggable_protocol_tree.models.row import GroupRow


def group_boundaries(row_manager, scope_paths=None):
    """Return ``(starts, ends)`` for the frames of
    ``row_manager.iter_execution_frames(scope_paths)``.

    ``starts`` maps a frame index to the groups whose first step it is,
    outermost first; ``ends`` maps one to the groups whose last step it is,
    innermost first. A group's repetitions count as one stretch, so a 3x group
    appears once in each; inside a 2x group it appears twice. A group without
    steps, and one outside the scope, appears in neither.
    """
    starts = {}
    ends = {}

    if scope_paths is None:
        roots = list(row_manager.root.children)
    else:
        roots = [
            row_manager.get_row(path)
            for path in row_manager.run_scope_roots(scope_paths)
        ]

    # The root's own repetitions count as in iter_execution_frames.
    passes = _repetitions(row_manager.root) if scope_paths is None else 1
    frame_index = 0

    for _ in range(passes):
        for row in roots:
            frame_index = _mark_boundaries(row, frame_index, starts, ends)

    return starts, ends


def _mark_boundaries(row, first_frame, starts, ends):
    """Record the groups at and under ``row``, whose first frame is
    ``first_frame``; return the index of the frame after its last."""
    next_frame = first_frame

    if not isinstance(row, GroupRow):
        return next_frame + _repetitions(row)

    for _ in range(_repetitions(row)):
        for child in row.children:
            next_frame = _mark_boundaries(child, next_frame, starts, ends)

    if next_frame > first_frame:
        # Nested groups are recorded by now: start before them, end after them.
        starts.setdefault(first_frame, []).insert(0, row)
        ends.setdefault(next_frame - 1, []).append(row)

    return next_frame


def _repetitions(row):
    """Same contract as ``RowManager.iter_execution_frames``."""
    return max(1, int(getattr(row, "repetitions", 1) or 1))
