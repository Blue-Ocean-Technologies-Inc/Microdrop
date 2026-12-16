# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for PluginAccessController routing, filtering, and composition."""

# Standard library imports.
import json
import logging
from datetime import datetime, timedelta, timezone

# Microdrop package imports.
from plugin_access_controller.consts import (
    PLUGIN_ACCESS_CREDENTIALS_CHANGED,
    PLUGIN_ACCESS_REFRESH_REQUEST,
    PLUGIN_ACCESS_SNAPSHOT_REQUEST,
    AccessSnapshotRequest,
    ChannelEligibility,
    CredentialsChangedMessage,
    RefreshAccessRequest,
)
from plugin_access_controller.controller import (
    PluginAccessController,
    discover_local_channels,
)
from plugin_access_controller.plugin import PluginAccessControllerPlugin
from plugin_access_controller.services.access_store import AccessStore
from plugin_access_controller.services.channel_access_service import (
    ChannelAccessService,
)
from plugin_access_controller.services.channel_probe import (
    AnonymousProbeOutcome,
    AuthCheckOutcome,
    ChannelProbeService,
)

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage

PRIVATE_CHANNEL = "https://prefix.dev/org/lab"
PUBLIC_CHANNEL = "https://prefix.dev/microdrop-plugins"


class _FakeProbe(ChannelProbeService):
    def probe_anonymous(self, _channel_url):
        return AnonymousProbeOutcome.PRIVATE

    def probe_authenticated(self, _channel_url):
        return AuthCheckOutcome.AUTHORIZED


def _make_controller(tmp_path):
    published = []
    scheduled = []
    service = ChannelAccessService(
        environment_id="env-local",
        origin="listener.local",
        store=AccessStore(path=tmp_path / "plugin_access.json"),
        probe=_FakeProbe(),
    )
    controller = PluginAccessController(
        environment_id="env-local",
        origin="listener.local",
        service=service,
        discover_channels=lambda: [PUBLIC_CHANNEL, PRIVATE_CHANNEL],
        publish_status=published.append,
        schedule_probe=lambda url, gen, force: scheduled.append((url, gen, force)),
    )

    return controller, published, scheduled


def test_foreign_environment_messages_are_ignored(tmp_path):
    controller, published, scheduled = _make_controller(tmp_path)

    for topic, payload in [
        (
            PLUGIN_ACCESS_REFRESH_REQUEST,
            RefreshAccessRequest(
                environment_id="env-other",
                origin="listener.other",
                request_id="r1",
            ).model_dump_json(),
        ),
        (
            PLUGIN_ACCESS_SNAPSHOT_REQUEST,
            AccessSnapshotRequest(
                environment_id="env-other",
                origin="listener.other",
                request_id="r2",
            ).model_dump_json(),
        ),
        (
            PLUGIN_ACCESS_CREDENTIALS_CHANGED,
            CredentialsChangedMessage(
                environment_id="env-other",
                origin="listener.other",
                host="prefix.dev",
                generation=5,
                signed_out=True,
            ).model_dump_json(),
        ),
    ]:
        controller.handle_message(
            TimestampedMessage(content=payload, timestamp=None), topic
        )

    assert published == []
    assert scheduled == []


def test_refresh_ignores_unknown_arbitrary_urls(tmp_path):
    controller, _published, scheduled = _make_controller(tmp_path)
    req = RefreshAccessRequest(
        environment_id="env-local",
        origin="listener.local",
        request_id="r3",
        channels=[PRIVATE_CHANNEL, "https://evil.example.com/unregistered"],
        force=True,
    )

    controller.handle_message(
        TimestampedMessage(content=req.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_REFRESH_REQUEST,
    )

    assert [url for url, _gen, _force in scheduled] == [PRIVATE_CHANNEL]


def test_credentials_changed_sign_out_and_sign_in(tmp_path):
    controller, published, scheduled = _make_controller(tmp_path)
    controller.execute_probe(PRIVATE_CHANNEL)
    published.clear()

    sign_out = CredentialsChangedMessage(
        environment_id="env-local",
        origin="listener.local",
        host="prefix.dev",
        generation=1,
        signed_out=True,
    )
    controller.handle_message(
        TimestampedMessage(content=sign_out.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_CREDENTIALS_CHANGED,
    )

    assert len(published) == 1
    assert (
        published[-1].channels[PRIVATE_CHANNEL].eligibility is ChannelEligibility.LOCKED
    )
    assert scheduled == []

    sign_in = CredentialsChangedMessage(
        environment_id="env-local",
        origin="listener.local",
        host="prefix.dev",
        generation=2,
        signed_out=False,
    )
    controller.handle_message(
        TimestampedMessage(content=sign_in.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_CREDENTIALS_CHANGED,
    )

    assert [url for url, _gen, _force in scheduled] == [PUBLIC_CHANNEL, PRIVATE_CHANNEL]


def test_plugin_exposes_actor_routes_and_id():
    plugin = PluginAccessControllerPlugin()

    assert plugin.id == "plugin_access_controller.plugin"
    assert len(plugin.actor_topic_routing) == 1


def test_sign_in_keeps_running_grants_without_interim_locked_publish(tmp_path):
    controller, published, scheduled = _make_controller(tmp_path)
    controller.execute_probe(PRIVATE_CHANNEL)
    assert (
        controller.service.channels[PRIVATE_CHANNEL].eligibility
        is ChannelEligibility.ALLOWED
    )
    published.clear()
    scheduled.clear()

    sign_in = CredentialsChangedMessage(
        environment_id="env-local",
        origin="listener.local",
        host="prefix.dev",
        generation=2,
        signed_out=False,
    )
    controller.handle_message(
        TimestampedMessage(content=sign_in.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_CREDENTIALS_CHANGED,
    )

    assert published == []
    assert controller.service.host_generation("prefix.dev") == 2
    assert (
        controller.service.channels[PRIVATE_CHANNEL].eligibility
        is ChannelEligibility.ALLOWED
    )
    assert [url for url, _gen, _force in scheduled] == [PUBLIC_CHANNEL, PRIVATE_CHANNEL]


def test_credential_bearing_urls_never_probed_stored_published_or_logged(
    tmp_path, caplog
):
    secret_a = "user_secret_alpha_999"
    secret_b = "tok_secret_beta_888"
    userinfo_url = f"https://alice:{secret_a}@prefix.dev/org/lab"
    token_path_url = f"https://conda.anaconda.org/t/{secret_b}/org/lab"

    meta_dir = tmp_path / "conda-meta"
    meta_dir.mkdir()
    (meta_dir / "pkg-a-1.0-0.json").write_text(
        json.dumps({"name": "pkg-a", "channel": f"{userinfo_url}/noarch"}),
        encoding="utf-8",
    )
    (meta_dir / "pkg-b-1.0-0.json").write_text(
        json.dumps({"name": "pkg-b", "channel": f"{token_path_url}/noarch"}),
        encoding="utf-8",
    )

    store_path = tmp_path / "plugin_access.json"
    published = []
    scheduled = []
    service = ChannelAccessService(
        environment_id="env-local",
        origin="listener.local",
        store=AccessStore(path=store_path),
        probe=_FakeProbe(),
    )
    controller = PluginAccessController(
        environment_id="env-local",
        origin="listener.local",
        service=service,
        discover_channels=lambda: [PUBLIC_CHANNEL, userinfo_url, token_path_url],
        publish_status=published.append,
        schedule_probe=lambda url, gen, force: scheduled.append((url, gen, force)),
    )

    with caplog.at_level(logging.DEBUG):
        discovered = discover_local_channels(
            tmp_path,
            channels_file=tmp_path / "missing.ini",
            package_names={"pkg-a", "pkg-b"},
        )
        controller.schedule_recheck()
        assert controller.execute_probe(userinfo_url) is None
        assert controller.execute_probe(token_path_url) is None

    assert all(secret_a not in u and secret_b not in u for u in discovered)
    assert [u for u, _g, _f in scheduled] == [PUBLIC_CHANNEL]

    published_blob = "\n".join(msg.model_dump_json() for msg in published)
    stored_blob = store_path.read_text(encoding="utf-8") if store_path.is_file() else ""

    for secret in (secret_a, secret_b):
        assert secret not in published_blob
        assert secret not in stored_blob
        assert secret not in caplog.text


def test_saved_renewal_is_republished_at_the_same_revision(tmp_path):
    controller, published, _scheduled = _make_controller(tmp_path)
    now = [datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)]
    controller.service.clock = lambda: now[0]

    first = controller.execute_probe(PRIVATE_CHANNEL)
    revision = controller.service.revision
    count = len(published)

    # A renewal inside the save interval stays unsaved and unpublished.
    now[0] += timedelta(minutes=15)
    controller.execute_probe(PRIVATE_CHANNEL)

    assert len(published) == count

    now[0] += timedelta(hours=2)
    renewed = controller.execute_probe(PRIVATE_CHANNEL)

    assert len(published) == count + 1
    assert published[-1].revision == revision
    assert renewed.valid_until_utc != first.valid_until_utc
    assert published[-1].channels[PRIVATE_CHANNEL].valid_until_utc == (
        renewed.valid_until_utc
    )


def test_authorised_probe_after_lapsed_grace_is_published(tmp_path):
    controller, published, _scheduled = _make_controller(tmp_path)
    now = [datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)]
    controller.service.clock = lambda: now[0]
    controller.service.grace_seconds_provider = lambda: 7 * 86400

    controller.execute_probe(PRIVATE_CHANNEL)

    # Resume from a suspend longer than the grace: another channel's probe
    # saves state and publishes the private grant as expired.
    now[0] += timedelta(days=8)
    controller.execute_probe("https://prefix.dev/org/other")
    expired = published[-1].channels[PRIVATE_CHANNEL]

    assert expired.eligibility is ChannelEligibility.LOCKED

    count = len(published)
    controller.execute_probe(PRIVATE_CHANNEL)

    assert len(published) == count + 1
    assert published[-1].channels[PRIVATE_CHANNEL].eligibility is (
        ChannelEligibility.ALLOWED
    )
