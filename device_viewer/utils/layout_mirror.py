# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The content hash and device check the layout mirror decides by."""

# Standard library imports.
import hashlib
import json


def snapshot_sha256(snapshot):
    """Return the SHA-256 of ``snapshot`` (plain JSON data): equal content
    hashes the same whatever its dicts' key order."""
    text = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def same_device(device_sha256, other_device_sha256):
    """Whether two viewers have the same device loaded: both have one, and
    its content hashes the same."""
    return bool(device_sha256) and device_sha256 == other_device_sha256
