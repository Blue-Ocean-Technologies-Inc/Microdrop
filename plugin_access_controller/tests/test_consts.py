# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for plugin_access_controller contracts and installation identity."""

# Third-party imports.
import pytest
from pydantic import ValidationError

# Microdrop package imports.
from plugin_access_controller.consts import (
    ACTOR_TOPIC_DICT,
    APP_GLOBALS_KEYS,
    DEFAULT_OFFLINE_GRACE_DAYS,
    LISTENER_ACTOR_NAME,
    PLUGIN_ACCESS_CREDENTIALS_CHANGED,
    PLUGIN_ACCESS_REFRESH_REQUEST,
    PLUGIN_ACCESS_SNAPSHOT_REQUEST,
    PLUGIN_ACCESS_STATUS,
    PLUGIN_ACCESS_STATUS_KEY,
    RECHECK_INTERVAL_S,
    AccessSnapshotRequest,
    AccessStatusMessage,
    ChannelEligibility,
    ChannelStatus,
    ChannelVisibility,
    CredentialsChangedMessage,
    RefreshAccessRequest,
    access_status_publisher,
    credentials_changed_publisher,
    plugin_access_status_key,
    refresh_access_publisher,
    snapshot_access_publisher,
)

# Microdrop utils imports.
from microdrop_utils import json_state_file
from microdrop_utils.plugin_access import get_environment_id


def test_environment_id_survives_failed_state_write(tmp_path, monkeypatch):
    state_dir = tmp_path / "unwritable"
    state_dir.touch()
    errors = []
    monkeypatch.setattr(json_state_file.logger, "error", errors.append)

    env_prefix = tmp_path / "env"
    first = get_environment_id(env_prefix, state_dir=state_dir)
    second = get_environment_id(env_prefix / ".." / "env", state_dir=state_dir)

    assert first == second
    assert len(errors) == 1


def test_actor_topic_dict_and_app_globals_keys():
    topics = ACTOR_TOPIC_DICT[LISTENER_ACTOR_NAME]

    assert PLUGIN_ACCESS_REFRESH_REQUEST in topics
    assert PLUGIN_ACCESS_SNAPSHOT_REQUEST in topics
    assert PLUGIN_ACCESS_CREDENTIALS_CHANGED in topics
    assert PLUGIN_ACCESS_STATUS not in topics
    assert APP_GLOBALS_KEYS == [PLUGIN_ACCESS_STATUS_KEY]
    assert plugin_access_status_key("env-1") == "plugin_access.status.env-1"
    assert DEFAULT_OFFLINE_GRACE_DAYS == 7
    assert RECHECK_INTERVAL_S == 900


def test_publishers_bind_topics_and_models():
    assert refresh_access_publisher.topic == PLUGIN_ACCESS_REFRESH_REQUEST
    assert refresh_access_publisher.validator_class is RefreshAccessRequest
    assert snapshot_access_publisher.topic == PLUGIN_ACCESS_SNAPSHOT_REQUEST
    assert snapshot_access_publisher.validator_class is AccessSnapshotRequest
    assert credentials_changed_publisher.topic == PLUGIN_ACCESS_CREDENTIALS_CHANGED
    assert credentials_changed_publisher.validator_class is CredentialsChangedMessage
    assert access_status_publisher.topic == PLUGIN_ACCESS_STATUS
    assert access_status_publisher.validator_class is AccessStatusMessage


def test_contract_models_validate_and_reject_extra_fields():
    status = ChannelStatus(
        channel_url="https://prefix.dev/org/lab",
        visibility=ChannelVisibility.PRIVATE,
        eligibility=ChannelEligibility.ALLOWED,
        generation=2,
        last_validated_utc="2026-12-15T12:00:00Z",
        valid_until_utc="2026-12-22T12:00:00Z",
    )
    msg = AccessStatusMessage(
        environment_id="env-abc",
        origin="listener.1",
        revision=3,
        checked_at="2026-12-15T12:00:00Z",
        channels={status.channel_url: status},
    )

    assert msg.channels[status.channel_url].visibility is ChannelVisibility.PRIVATE
    assert msg.channels[status.channel_url].eligibility is ChannelEligibility.ALLOWED

    with pytest.raises(ValidationError):
        CredentialsChangedMessage(
            environment_id="env-abc",
            origin="listener.1",
            host="prefix.dev",
            generation=1,
            signed_out=False,
            token="should-never-be-accepted",
        )

    with pytest.raises(ValidationError):
        RefreshAccessRequest(
            environment_id="",
            origin="listener.1",
            request_id="req-1",
        )


def test_environment_id_persists_per_canonical_prefix(tmp_path):
    env_a = tmp_path / "env_a"
    env_b = tmp_path / "env_b"
    env_a.mkdir()
    env_b.mkdir()
    state_dir = tmp_path / "app_home"

    id_a1 = get_environment_id(env_a, state_dir=state_dir)
    id_a2 = get_environment_id(env_a, state_dir=state_dir)
    id_b = get_environment_id(env_b, state_dir=state_dir)

    assert id_a1 == id_a2
    assert id_a1 != id_b
    assert len(id_a1) == 32
