# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Persistent per-(OS account, pixi environment) installation identity helpers."""

# Standard library imports.
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

# Enthought library imports.
from traits.etsconfig.api import ETSConfig

# Local imports.
from .json_state_file import read_json_state, write_json_state

#: Filename under ETSConfig.application_home storing environment ids.
_INSTALLATION_ID_FILENAME = "plugin_access_installations.json"

#: Maximum backward clock skew tolerated before invalidating an offline grant.
CLOCK_ROLLBACK_SKEW_SECONDS = 5 * 60

_installation_ids_lock = Lock()
_unsaved_installation_ids = {}


def utc_now():
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def parse_utc(value):
    """Parse an ISO-8601 UTC timestamp string into a timezone-aware datetime."""
    if not value or not isinstance(value, str):
        return None

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))

    except ValueError:
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def is_older_snapshot(revision, checked_at, seen_revision, seen_checked_at):
    """True when a status snapshot predates the one already applied: a lower
    revision, or the same revision checked earlier (renewals republish at the
    same revision, and an older one may arrive after a newer one)."""
    if revision != seen_revision:
        return revision < seen_revision

    if checked_at is None or seen_checked_at is None:
        return False

    return checked_at < seen_checked_at


def canonical_environment_prefix(env_prefix=None):
    """Return the canonical string path of the active pixi environment."""
    raw = env_prefix if env_prefix is not None else sys.prefix

    return str(Path(raw).resolve())


def installation_identity_file(state_dir=None):
    """Return the path of the JSON file holding installation identifiers."""
    base = (
        Path(state_dir) if state_dir is not None else Path(ETSConfig.application_home)
    )

    return base / _INSTALLATION_ID_FILENAME


def get_environment_id(env_prefix=None, *, state_dir=None):
    """Return the persistent random installation id for this OS account and
    canonical pixi environment.

    Same-account processes sharing the same pixi environment receive the same
    identifier; distinct environments or accounts receive distinct random ids.
    """
    prefix_key = canonical_environment_prefix(env_prefix)
    path = installation_identity_file(state_dir=state_dir)

    with _installation_ids_lock:
        if prefix_key in _unsaved_installation_ids:
            return _unsaved_installation_ids[prefix_key]

        return _load_or_create_installation_id(prefix_key, path)


def _load_or_create_installation_id(prefix_key, path):
    data = read_json_state(path) or {}
    installations = data.get("installations")

    if not isinstance(installations, dict):
        installations = {}

    existing = installations.get(prefix_key)

    if isinstance(existing, str) and existing.strip():
        return existing.strip()

    new_id = uuid.uuid4().hex
    installations[prefix_key] = new_id

    # The state-file writer logs the failure. Caching avoids repeat writes.
    if not write_json_state(path, {"installations": installations}):
        _unsaved_installation_ids[prefix_key] = new_id

    return new_id
