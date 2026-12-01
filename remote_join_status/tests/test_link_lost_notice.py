# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A takeover shows only the join's own notice, not "keeps retrying"."""

# Microdrop utils imports.
from microdrop_utils.remote_join import LINK_LOST, JoinedRemote, JoinLink

# Local imports.
from ..consts import ROLE_CLIENT
from ..controllers import join_status_controller
from ..controllers.join_status_controller import JoinStatusController
from ..models.remote_join_status import RemoteJoinStatus


def notices_for(monkeypatch, taken):
    """Mirror a lost link into a client's model; return the notices shown."""
    shown = []
    monkeypatch.setattr(
        join_status_controller, "information", lambda *args, **kw: shown.append(args)
    )

    link = JoinLink(state=LINK_LOST, taken=taken)
    joined = JoinedRemote(name="pi", link=link)
    controller = JoinStatusController(
        model=RemoteJoinStatus(role=ROLE_CLIENT, joined=joined)
    )

    controller._mirror_link(None)

    return shown


def test_a_takeover_tells_no_retrying(monkeypatch):
    assert notices_for(monkeypatch, taken=True) == []


def test_a_long_outage_tells_it_keeps_retrying(monkeypatch):
    assert len(notices_for(monkeypatch, taken=False)) == 1
