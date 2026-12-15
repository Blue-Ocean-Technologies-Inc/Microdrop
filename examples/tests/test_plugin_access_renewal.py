# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure unit test: a renewed grant reaches a running frontend's gate."""

# Standard library imports.
from datetime import datetime, timedelta, timezone

# Microdrop package imports.
from plugin_access_controller.controller import PluginAccessController
from plugin_access_controller.services.access_store import AccessStore
from plugin_access_controller.services.channel_access_service import (
    ChannelAccessService,
)
from plugin_access_controller.services.channel_probe import (
    AnonymousProbeOutcome,
    AuthCheckOutcome,
    ChannelProbeService,
)
from plugin_management.access_controller import PluginAccessFrontendController
from plugin_management.access_model import PluginAccessModel

# Microdrop utils imports.
from microdrop_utils.plugin_access import ActivationGate

ENVIRONMENT_ID = "env-renewal"
PRIVATE_CHANNEL = "https://prefix.dev/org/lab"
PRIVATE_DIST = "lab-plugin"


class _AuthorizedProbe(ChannelProbeService):
    def probe_anonymous(self, _channel_url):
        return AnonymousProbeOutcome.PRIVATE

    def probe_authenticated(self, _channel_url):
        return AuthCheckOutcome.AUTHORIZED


class _RecordingRunner:
    def __init__(self):
        self.reconciles = 0

    def submit_access_reconcile(self, *, defer_unload=False, on_complete=None):
        self.reconciles += 1
        on_complete({"loaded": [], "unloaded": [], "deferred_unload": [], "locked": []})


def test_renewal_moves_a_running_frontends_deadline_without_a_reconcile(tmp_path):
    now = [datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)]

    def clock():
        return now[0]

    published = []
    service = ChannelAccessService(
        environment_id=ENVIRONMENT_ID,
        origin="listener.backend",
        store=AccessStore(path=tmp_path / "plugin_access.json"),
        probe=_AuthorizedProbe(),
        clock=clock,
        grace_seconds_provider=lambda: 7 * 86400,
    )
    backend = PluginAccessController(
        environment_id=ENVIRONMENT_ID,
        origin="listener.backend",
        service=service,
        discover_channels=lambda: [PRIVATE_CHANNEL],
        publish_status=published.append,
        schedule_probe=lambda *_args: None,
    )
    gate = ActivationGate(
        environment_id=ENVIRONMENT_ID,
        state_path=tmp_path / "frontend_state.json",
        clock=clock,
        ownership_provider=lambda: ({}, {"lab_pkg": PRIVATE_DIST}, {PRIVATE_DIST}),
        package_channels_provider=lambda _names=None: {PRIVATE_DIST: PRIVATE_CHANNEL},
        package_dependencies_provider=lambda _names=None: {PRIVATE_DIST: set()},
    )
    runner = _RecordingRunner()
    frontend = PluginAccessFrontendController(
        model=PluginAccessModel(environment_id=ENVIRONMENT_ID),
        access_gate=gate,
        job_runner=runner,
        dispatch=lambda fn, *args: fn(*args),
    )

    backend.execute_probe(PRIVATE_CHANNEL)
    frontend._apply_status_on_gui(published[-1])
    startup_reconciles = runner.reconciles

    # Daily use: renewed a day before the first grant would expire.
    now[0] += timedelta(days=6)
    backend.execute_probe(PRIVATE_CHANNEL)
    frontend._apply_status_on_gui(published[-1])

    # Past the first deadline the running frontend still holds a grant.
    now[0] += timedelta(days=2)

    assert gate.is_distribution_authorized(PRIVATE_DIST)
    assert runner.reconciles == startup_reconciles
