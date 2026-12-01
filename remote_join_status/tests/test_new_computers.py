# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The "Allow new computers to connect" model and controller, with the
service polled by hand against a fake helper."""

# Microdrop package imports.
from remote_join_status.consts import (
    ENROLLMENT_GLYPH_COLOR,
    IDLE_GLYPH_COLOR,
    JOINED_GLYPH_COLOR,
    ROLE_CLIENT,
    ROLE_HOST,
    SSH_ENROLLMENT_NOT_SET_UP_HINT,
)
from remote_join_status.controllers.new_computers_controller import (
    NewComputersController,
)
from remote_join_status.models.new_computer_enrollment import (
    EnrollmentStatus,
    NewComputerEnrollment,
)
from remote_join_status.models.remote_join_status import RemoteJoinStatus

# --- Model -------------------------------------------------------------------------


def test_switch_follows_the_helper():
    model = NewComputerEnrollment(busy=True)

    model.apply_status(
        EnrollmentStatus(available=True, enabled=True, remaining_s=600, checked_at=5.0)
    )

    assert model.allowed and model.enabled and model.can_toggle
    assert model.hint == ""
    assert model.countdown_text == "Turns off in 10:00"


def test_switch_is_disabled_when_not_set_up():
    model = NewComputerEnrollment()

    model.apply_status(EnrollmentStatus(available=False))

    assert not model.can_toggle
    assert model.hint == SSH_ENROLLMENT_NOT_SET_UP_HINT


def test_countdown_runs_on_ticks_and_stops_at_zero():
    model = NewComputerEnrollment()
    model.apply_status(
        EnrollmentStatus(available=True, enabled=True, remaining_s=65, checked_at=100.0)
    )

    model.now = 105.4
    assert model.countdown_text == "Turns off in 1:00"

    model.now = 300.0
    assert model.countdown_text == "Turns off in 0:00"


def test_answer_without_a_state_keeps_the_last_known_state():
    model = NewComputerEnrollment()
    model.apply_status(
        EnrollmentStatus(
            available=True,
            enabled=True,
            remaining_s=65,
            checked_at=100.0,
            host_keys=["ssh-ed25519 SHA256:abc"],
        )
    )
    model.busy = True
    model.allowed = False

    model.apply_status(
        EnrollmentStatus(
            available=True, state_known=False, checked_at=110.0, error="Timed out"
        )
    )

    assert model.enabled and model.allowed and not model.busy
    assert model.error == "Timed out"
    assert model.host_keys == ["ssh-ed25519 SHA256:abc"]

    model.now = 110.0
    assert model.countdown_text == "Turns off in 0:55"


def test_countdown_without_a_timer():
    model = NewComputerEnrollment()

    model.apply_status(EnrollmentStatus(available=True, enabled=True))

    assert "no time limit" in model.countdown_text


def test_address_and_host_key_rows():
    model = NewComputerEnrollment(host_name="dropbot")

    model.apply_status(
        EnrollmentStatus(
            available=True,
            enabled=True,
            host_keys=["ssh-ed25519 SHA256:a", "ssh-rsa SHA256:b"],
            addresses=["192.168.1.20", "10.0.0.5"],
        )
    )

    assert model.address_text == "dropbot (192.168.1.20, 10.0.0.5)"
    assert model.host_key_text == "ssh-ed25519 SHA256:a\nssh-rsa SHA256:b"


def test_portable_icon_shows_unmirrored_teal_while_open():
    status = RemoteJoinStatus(role=ROLE_HOST)
    assert not status.visible

    status.enrollment.supported = True
    assert status.visible
    assert status.glyph_color == IDLE_GLYPH_COLOR

    status.enrollment.enabled = True
    assert status.glyph_color == ENROLLMENT_GLYPH_COLOR
    assert "New computers can connect" in status.tooltip

    status.lease.host = "laptop"
    assert status.glyph_color == JOINED_GLYPH_COLOR
    assert status.tooltip.startswith("Mirrored by laptop")


def test_joined_computer_never_offers_the_switch():
    status = RemoteJoinStatus(role=ROLE_CLIENT)

    assert not status.enrollment.supported


# --- Controller ------------------------------------------------------------------


def make_controller(service):
    controller = NewComputersController(model=NewComputerEnrollment(), service=service)
    controller.apply_status(service.poll_once())

    return controller


def test_switching_on_runs_the_helper_once(service, helper):
    controller = make_controller(service)
    model = controller.model

    model.allowed = True

    assert model.busy and not model.can_toggle

    controller.apply_status(service.poll_once())

    assert helper.calls == ["status", "on"]
    assert model.enabled and model.allowed and not model.busy
    assert model.countdown_text == "Turns off in 10:00"

    # The switch following the answer asked for nothing more.
    assert service.poll_once() is None


def test_answer_older_than_the_switch_is_dropped(service, helper):
    controller = make_controller(service)
    model = controller.model
    stale = service.call_helper("status")
    stale.generation = service.generation

    model.allowed = True
    controller.apply_status(stale)

    assert model.allowed and model.busy


def test_timer_turning_off_moves_the_switch_without_a_request(service, helper, clock):
    controller = make_controller(service)
    model = controller.model
    model.allowed = True
    controller.apply_status(service.poll_once())

    # The helper's timer fires; the next read finds it off.
    helper.enabled, helper.remaining_s = False, None
    clock.now += 601
    controller.apply_status(service.poll_once())

    assert not model.enabled and not model.allowed
    assert helper.calls == ["status", "on", "status"]


def test_switching_off(service, helper):
    controller = make_controller(service)
    model = controller.model
    model.allowed = True
    controller.apply_status(service.poll_once())

    model.allowed = False
    controller.apply_status(service.poll_once())

    assert helper.calls[-1] == "off"
    assert not model.enabled and not model.busy
