# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Topic names, Pydantic contracts, app-globals keys, and timing constants for
``plugin_access_controller``."""

# Standard library imports.
from enum import Enum

# Third-party imports.
from pydantic import BaseModel, ConfigDict, Field

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher

#: This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

#: Envisage plugin id of PluginAccessControllerPlugin.
PLUGIN_ID = f"{PKG}.plugin"

#: Dramatiq listener actor name for backend access requests and signals.
LISTENER_ACTOR_NAME = f"{PKG}_listener"

#: Separate local probe actor name (uses its own retry/backoff options).
PROBE_ACTOR_NAME = f"{PKG}_probe_channel"

# ---------------------------------------------------------------------------
# Topics
# ---------------------------------------------------------------------------

#: Frontend -> backend: ask the backend to re-probe channels.
PLUGIN_ACCESS_REFRESH_REQUEST = "plugin_access/requests/refresh"

#: Frontend -> backend: ask the backend to republish the current snapshot.
PLUGIN_ACCESS_SNAPSHOT_REQUEST = "plugin_access/requests/snapshot"

#: Frontend -> backend and local consumers: local host credentials changed.
PLUGIN_ACCESS_CREDENTIALS_CHANGED = "plugin_access/signals/credentials_changed"

#: Backend -> frontend and local consumers: sanitized channel access status.
PLUGIN_ACCESS_STATUS = "plugin_access/signals/status"

#: Topics subscribed by the backend listener actor.
ACTOR_TOPIC_DICT = {
    LISTENER_ACTOR_NAME: [
        PLUGIN_ACCESS_REFRESH_REQUEST,
        PLUGIN_ACCESS_SNAPSHOT_REQUEST,
        PLUGIN_ACCESS_CREDENTIALS_CHANGED,
    ]
}

# ---------------------------------------------------------------------------
# App-globals keys
# ---------------------------------------------------------------------------

#: Redis app_globals key template for the latest sanitized access snapshot.
PLUGIN_ACCESS_STATUS_KEY = "plugin_access.status.{environment_id}"

#: Keys owned by this plugin in Redis app_globals.
APP_GLOBALS_KEYS = [PLUGIN_ACCESS_STATUS_KEY]


def plugin_access_status_key(environment_id):
    """Format the app_globals status key for ``environment_id``."""
    return PLUGIN_ACCESS_STATUS_KEY.format(environment_id=environment_id)


# ---------------------------------------------------------------------------
# Timing, persistence, and preferences constants
# ---------------------------------------------------------------------------

#: HTTP timeout (seconds) for anonymous channel classification probes.
PROBE_TIMEOUT_S = 5.0

#: Bounded subprocess timeout (seconds) for pixi CLI credential/access checks.
CREDENTIAL_SUBPROCESS_TIMEOUT_S = 20.0

#: Online re-check cadence (seconds): every 15 minutes.
RECHECK_INTERVAL_S = 15 * 60

#: Validity (seconds) of an online grant under a zero-day offline grace. Two
#: re-check intervals, because each re-check lands a fixed period plus probe
#: latency after the last one and a single interval would lapse just before it.
ZERO_GRACE_GRANT_S = 2 * RECHECK_INTERVAL_S

#: Default offline grace window (days) after the last successful validation.
DEFAULT_OFFLINE_GRACE_DAYS = 7

#: Shortest interval (seconds) between rewrites of a renewed private grant
#: whose visibility and eligibility did not change.
VALIDATION_PERSIST_INTERVAL_S = 60 * 60

#: Preferences node for plugin access settings.
PREFERENCES_PATH = f"microdrop.{PKG}"

#: Preferences key storing the offline grace window in days.
OFFLINE_GRACE_DAYS_PREF_KEY = f"{PREFERENCES_PATH}.offline_grace_days"

#: Persisted backend observation file under ETSConfig.application_home.
PLUGIN_ACCESS_STATE_FILENAME = "plugin_access.json"

#: Persisted installation-id mapping file under ETSConfig.application_home.
INSTALLATION_ID_FILENAME = "plugin_access_installations.json"

#: Probe actor retry/backoff/time-limit options (milliseconds for backoff/limit).
PROBE_ACTOR_MAX_RETRIES = 2
PROBE_ACTOR_MIN_BACKOFF_MS = 1000
PROBE_ACTOR_MAX_BACKOFF_MS = 5000
PROBE_ACTOR_TIME_LIMIT_MS = 30000

# ---------------------------------------------------------------------------
# Enums and Pydantic contracts
# ---------------------------------------------------------------------------


class ChannelVisibility(str, Enum):
    """Observed privacy classification of a conda channel."""

    PUBLIC = "public"
    PRIVATE = "private"
    UNKNOWN = "unknown"


class ChannelEligibility(str, Enum):
    """Effective runtime eligibility of plugins installed from a channel."""

    ALLOWED = "allowed"
    LOCKED = "locked"
    GRACE = "grace"
    PENDING = "pending"


class ChannelStatus(BaseModel):
    """Sanitized access status for one normalized conda channel URL."""

    model_config = ConfigDict(extra="forbid")

    channel_url: str
    visibility: ChannelVisibility
    eligibility: ChannelEligibility
    reason: str = ""
    generation: int = 0
    last_validated_utc: str | None = None
    valid_until_utc: str | None = None
    #: The grant predates a sign-in not yet confirmed by an authorised probe.
    revalidation_pending: bool = False
    #: Why a locked channel is locked when signing in cannot cure it, one of
    #: ``microdrop_utils.plugin_access_decisions.LOCK_KINDS``; "" for sign-in.
    lock_kind: str = ""


class RefreshAccessRequest(BaseModel):
    """Request the backend to probe installed or registered channels."""

    model_config = ConfigDict(extra="forbid")

    environment_id: str = Field(min_length=1)
    origin: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    channels: list[str] = Field(default_factory=list)
    force: bool = False


class AccessSnapshotRequest(BaseModel):
    """Request the backend to publish its latest access snapshot."""

    model_config = ConfigDict(extra="forbid")

    environment_id: str = Field(min_length=1)
    origin: str = Field(min_length=1)
    request_id: str = Field(min_length=1)


class CredentialsChangedMessage(BaseModel):
    """Announcement that local credentials for ``host`` changed."""

    model_config = ConfigDict(extra="forbid")

    environment_id: str = Field(min_length=1)
    origin: str = Field(min_length=1)
    host: str = Field(min_length=1)
    generation: int = Field(ge=0)
    signed_out: bool


class AccessStatusMessage(BaseModel):
    """Sanitized per-channel access snapshot published by the backend."""

    model_config = ConfigDict(extra="forbid")

    environment_id: str = Field(min_length=1)
    origin: str = Field(min_length=1)
    revision: int = Field(ge=0)
    checked_at: str = Field(min_length=1)
    initial_probe_complete: bool = True
    signed_out_hosts: list[str] = Field(default_factory=list)
    channels: dict[str, ChannelStatus] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Validated publishers
# ---------------------------------------------------------------------------

refresh_access_publisher = ValidatedTopicPublisher(
    topic=PLUGIN_ACCESS_REFRESH_REQUEST,
    validator_class=RefreshAccessRequest,
)
snapshot_access_publisher = ValidatedTopicPublisher(
    topic=PLUGIN_ACCESS_SNAPSHOT_REQUEST,
    validator_class=AccessSnapshotRequest,
)
credentials_changed_publisher = ValidatedTopicPublisher(
    topic=PLUGIN_ACCESS_CREDENTIALS_CHANGED,
    validator_class=CredentialsChangedMessage,
)
access_status_publisher = ValidatedTopicPublisher(
    topic=PLUGIN_ACCESS_STATUS,
    validator_class=AccessStatusMessage,
)
