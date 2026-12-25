# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Save and load the protocol tree as compact JSON.

Format:
  {
    "schema_version": 1,
    "columns": [{"id": ..., "cls": "module.ClassName"}, ...],
    "fields":  ["depth", "uuid", "type", "name", ...col_ids],
    "rows":    [[depth, uuid, type, name, *values], ...]
  }

Depth encodes tree nesting: each row becomes a child of the most recent
open row at depth-1 during reconstruction. Group membership is derived
from sequence + depth — no separate shape structure is stored.
"""

# Standard library imports.
import errno
import importlib.util
import json
import os
import stat as stat_module
import uuid
from pathlib import Path
from typing import Iterator

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    PERSISTENCE_SCHEMA_VERSION,
    PROTOCOL_DROP_MAX_BYTES,
    PROTOCOL_FILE_EXTENSIONS,
)
from pluggable_protocol_tree.models._compound_adapters import _CompoundFieldAdapter
from pluggable_protocol_tree.models.row import GroupRow

# Microdrop utils imports.
from microdrop_utils.file_handler import write_atomically

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# These four fields are written per-row from node.row_type / node.name /
# node.uuid / nesting depth directly. The builtin type/name columns share
# those col_ids — serializing them again would duplicate both the field name
# in `fields` and the value in every row (a real bug observed in saved files).
_FIXED_ROW_METADATA_FIELDS = ("depth", "uuid", "type", "name")
_RESERVED_ROW_METADATA_FIELDS = frozenset(_FIXED_ROW_METADATA_FIELDS)
_VALID_ROW_TYPES = frozenset({"step", "group"})


def _is_exact_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_protocol_schema(data) -> None:
    """Validate that ``data`` has the structure written by ``serialize_tree``.

    Raises ``ValueError`` with a user-facing reason when ``data`` is not a
    MicroDrop protocol payload.
    """
    if not isinstance(data, dict):
        raise ValueError("Not a MicroDrop protocol file (expected a JSON object).")

    version = data.get("schema_version")

    if not _is_exact_int(version):
        raise ValueError("Not a MicroDrop protocol file (missing schema_version).")

    if version != PERSISTENCE_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported protocol schema version {version} "
            f"(expected {PERSISTENCE_SCHEMA_VERSION})."
        )

    columns = data.get("columns")

    if not isinstance(columns, list):
        raise ValueError("Not a MicroDrop protocol file (invalid columns list).")

    col_ids = []

    for spec in columns:
        if not isinstance(spec, dict):
            raise ValueError("Not a MicroDrop protocol file (invalid column spec).")

        col_id = spec.get("id")
        cls_path = spec.get("cls")

        if not isinstance(col_id, str) or not col_id:
            raise ValueError("Not a MicroDrop protocol file (invalid column id).")

        if not isinstance(cls_path, str) or not cls_path:
            raise ValueError("Not a MicroDrop protocol file (invalid column class).")

        col_ids.append(col_id)

    fields = data.get("fields")
    expected_fields = list(_FIXED_ROW_METADATA_FIELDS) + col_ids

    if not isinstance(fields, list) or fields != expected_fields:
        raise ValueError("Not a MicroDrop protocol file (invalid fields list).")

    rows = data.get("rows")

    if not isinstance(rows, list):
        raise ValueError("Not a MicroDrop protocol file (invalid rows list).")

    expected_row_len = len(fields)
    max_depth = 0

    for row in rows:
        if not isinstance(row, list) or len(row) != expected_row_len:
            raise ValueError("Not a MicroDrop protocol file (malformed row entry).")

        depth, uuid_, row_type, name = row[0], row[1], row[2], row[3]

        if not _is_exact_int(depth) or depth < 0 or depth > max_depth:
            raise ValueError("Not a MicroDrop protocol file (invalid row depth).")

        if not isinstance(uuid_, str):
            raise ValueError("Not a MicroDrop protocol file (invalid row uuid).")

        if row_type not in _VALID_ROW_TYPES:
            raise ValueError("Not a MicroDrop protocol file (invalid row type).")

        if not isinstance(name, str):
            raise ValueError("Not a MicroDrop protocol file (invalid row name).")

        max_depth = depth + 1 if row_type == "group" else depth

    metadata = data.get("protocol_metadata")

    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError("Not a MicroDrop protocol file (invalid protocol_metadata).")

    row_flags = data.get("row_flags")

    if row_flags is not None and not isinstance(row_flags, dict):
        raise ValueError("Not a MicroDrop protocol file (invalid row_flags).")


def read_valid_protocol_file(
    path,
    *,
    extensions=PROTOCOL_FILE_EXTENSIONS,
    max_bytes=PROTOCOL_DROP_MAX_BYTES,
) -> dict | None:
    """Read and schema-validate ``path``, returning its dict or ``None``."""
    file_path = Path(path)

    if file_path.suffix.lower() not in extensions:
        return None

    try:
        st = file_path.stat()
    except OSError:
        return None

    if not stat_module.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > max_bytes:
        return None

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        validate_protocol_schema(data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None

    return data


def is_valid_protocol_file(
    path,
    *,
    extensions=PROTOCOL_FILE_EXTENSIONS,
    max_bytes=PROTOCOL_DROP_MAX_BYTES,
) -> bool:
    """Return whether ``path`` is a readable, schema-valid MicroDrop protocol."""
    return (
        read_valid_protocol_file(path, extensions=extensions, max_bytes=max_bytes)
        is not None
    )


def _new_file_mode(folder):
    """The permissions a file newly created in ``folder`` gets.

    Read off an empty file made there: asking for the umask means changing
    it, for every thread of the process.
    """
    probe = folder / f".{uuid.uuid4().hex}.partial"
    probe.touch(exist_ok=False)

    try:
        return stat_module.S_IMODE(probe.stat().st_mode)
    finally:
        probe.unlink()


def write_protocol_file(path, data) -> None:
    """Write the protocol dict ``data`` to ``path`` as JSON; raise on failure,
    leaving the file already there as it was.

    A symlink stays one, with its target rewritten. A read-only file is
    refused: swapping a new file in would replace it on Linux.
    """
    content = json.dumps(data, indent=2).encode("utf-8")
    target = Path(os.path.realpath(path))
    mode = None

    if target.exists():
        if not os.access(target, os.W_OK):
            raise PermissionError(errno.EACCES, "The file is read-only", str(target))

        mode = stat_module.S_IMODE(target.stat().st_mode)

    write_atomically(target, content)

    if os.name == "nt" and mode is None:
        # A new file takes its folder's access rights there.
        return

    try:
        # The atomic write's aside file is private to the user; a new protocol
        # gets the permissions of any other new file.
        target.chmod(_new_file_mode(target.parent) if mode is None else mode)
    except OSError as e:
        # The protocol is saved; some file systems (a FAT USB stick) have no
        # permissions to set.
        logger.debug(f"Could not set the permissions of {target}: {e}")


def _persisted_cls_qualname(model) -> str:
    """The 'cls' qualname stored in column entries. For compound-field
    adapters, returns the compound MODEL class's qualname (importable);
    for ordinary single-cell models, returns the model's own class
    qualname."""
    if isinstance(model, _CompoundFieldAdapter):
        target = model.compound_model
    else:
        target = model
    return f"{type(target).__module__}.{type(target).__name__}"


def serialize_tree(root: GroupRow, columns: list, protocol_metadata=None) -> dict:
    """Build the full JSON dict for `root` using the given column set.

    `protocol_metadata` is a dict of namespaced settings (PPT-3:
    'electrode_to_channel'). Optional for backward compat with
    PPT-1/PPT-2 callers that don't pass it.
    """
    # Filter out builtin columns whose col_id matches a reserved row-metadata
    # field. Those values are already written from node.row_type / node.name /
    # node.uuid / depth — serializing them as ordinary columns duplicates the
    # field name in `fields` and the value in every row.
    columns = [
        c for c in columns if c.model.col_id not in _RESERVED_ROW_METADATA_FIELDS
    ]

    col_specs = []
    for c in columns:
        spec = {
            "id": c.model.col_id,
            "cls": _persisted_cls_qualname(c.model),
        }
        if isinstance(c.model, _CompoundFieldAdapter):
            spec["compound_id"] = c.model.compound_base_id
            spec["compound_field_id"] = c.model.field_id
        col_specs.append(spec)
    fields = ["depth", "uuid", "type", "name"] + [c["id"] for c in col_specs]

    rows_out = list(_walk_with_depth(root, columns, depth=0, skip_root=True))
    row_flags = {}
    collect_row_flags(root, row_flags, skip_root=True)

    return {
        "schema_version": PERSISTENCE_SCHEMA_VERSION,
        "protocol_metadata": dict(protocol_metadata or {}),
        "row_flags": row_flags,
        "columns": col_specs,
        "fields": fields,
        "rows": rows_out,
    }


def _walk_with_depth(
    node, columns: list, depth: int, skip_root: bool
) -> Iterator[list]:
    if not skip_root:
        vals = [depth, node.uuid, node.row_type, node.name]
        for col in columns:
            raw = col.model.get_value(node)
            vals.append(col.model.serialize(raw))
        yield vals
    if isinstance(node, GroupRow):
        for child in node.children:
            yield from _walk_with_depth(
                child, columns, depth + (0 if skip_root else 1), skip_root=False
            )


def repeat_duration_controls_in(payload, row_uuid) -> bool:
    """Whether Route Reps Dur controls the saved or copied row ``row_uuid``;
    False when ``payload`` has no ``row_flags`` (older files and copies) or
    malformed ones."""
    all_flags = payload.get("row_flags")

    if not isinstance(all_flags, dict):
        return False

    row_flags = all_flags.get(str(row_uuid))

    if not isinstance(row_flags, dict):
        return False

    return bool(row_flags.get("repeat_duration_controls", False))


def collect_row_flags(node, out: dict, skip_root: bool) -> None:
    """Populate ``out`` with {uuid: {"repeat_duration_controls": True}} for
    every row whose flag is True. False rows are omitted to keep saves
    compact (load defaults missing entries to False)."""
    if not skip_root and bool(getattr(node, "repeat_duration_controls", False)):
        out[node.uuid] = {"repeat_duration_controls": True}
    if isinstance(node, GroupRow):
        for child in node.children:
            collect_row_flags(child, out, skip_root=False)


def deserialize_tree(data: dict, columns: list, step_type, group_type):
    """Reconstruct a tree from a saved-JSON dict.

    Args:
        data: output of serialize_tree (possibly from another session).
        columns: live IColumn list to load values into.
        step_type: dynamic step subclass for this protocol.
        group_type: dynamic group subclass for this protocol.

    Returns (root, protocol_metadata) tuple; protocol_metadata is an
    empty dict if the JSON predates PPT-3.
    """
    live_by_col_id = {c.model.col_id: c for c in columns}
    col_specs: list = data["columns"]

    # Per-saved-column resolution: (col_id, live_col_or_None)
    resolved: list = []
    for spec in col_specs:
        col_id = spec["id"]
        cls_path = spec["cls"]
        live = live_by_col_id.get(col_id)
        if live is None:
            # Check spec availability without importing the module — actually
            # importing an unloaded plugin here can stall protocol load for
            # seconds just to pick a warning message.
            try:
                spec = importlib.util.find_spec(cls_path.rsplit(".", 1)[0])
            except (ImportError, ValueError):
                spec = None

            if spec is not None:
                logger.warning(
                    f"Column '{col_id}' exists in save but not in live column "
                    f"set — its values will be skipped."
                )
            else:
                logger.warning(
                    f"Column '{col_id}' class '{cls_path}' could not be "
                    f"found — plugin missing? Values will be skipped."
                )
        resolved.append((col_id, live))

    root = group_type(name="Root")
    stack: list = [root]

    first_value_idx = 4  # fields = depth, uuid, type, name, *col_ids
    for row_tuple in data["rows"]:
        depth = int(row_tuple[0])
        uuid_ = str(row_tuple[1])
        row_type = str(row_tuple[2])
        name = str(row_tuple[3])
        values = row_tuple[first_value_idx:]

        stack = stack[: depth + 1]  # trim to the right ancestor
        parent = stack[-1]

        row_cls = step_type if row_type == "step" else group_type
        row = row_cls(name=name, uuid=uuid_)
        row.repeat_duration_controls = repeat_duration_controls_in(data, uuid_)

        for (col_id, live_col), raw in zip(resolved, values):
            if live_col is None:
                continue
            setattr(row, col_id, live_col.model.deserialize(raw))

        # Runtime-derived column state (issue #541 locks and the like)
        # is never persisted; give each column a chance to rebuild it
        # now that every cell value is in place.
        for _col_id, live_col in resolved:
            if live_col is None:
                continue
            hook = getattr(live_col.model, "on_row_loaded", None)
            if hook is not None:
                hook(row)

        parent.add_row(row)

        if row_type == "group":
            stack.append(row)

    metadata = dict(data.get("protocol_metadata") or {})
    return root, metadata
