# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""finish_change picks the right ending: a plain confirmation when the change
is already live, the relaunch offer when it is not."""

# Standard library imports.
from types import SimpleNamespace

# Microdrop package imports.
from plugin_management import relaunch


def test_finish_change_informs_when_already_live(monkeypatch):
    seen = {}
    monkeypatch.setattr(relaunch, "information", lambda **kw: seen.update(kw))
    monkeypatch.setattr(
        relaunch, "confirm_and_relaunch", lambda *a: seen.update(relaunched=True)
    )

    relaunch.finish_change(None, "Installed and enabled <b>X</b>.", True)

    assert seen["message"] == "Installed and enabled <b>X</b>."
    assert "relaunched" not in seen


def test_finish_change_offers_relaunch_when_not_live(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        relaunch, "information", lambda **kw: seen.update(informed=True)
    )
    monkeypatch.setattr(
        relaunch, "confirm_and_relaunch", lambda task, msg: seen.update(msg=msg)
    )

    relaunch.finish_change(None, "Installed <b>X</b>.", False)

    assert seen["msg"] == "Installed <b>X</b>."
    assert "informed" not in seen


def test_finish_change_names_the_refusal_reason(monkeypatch):
    """The relaunch prompt must say WHY the change could not be applied live
    — a bare prompt reads as arbitrary nagging."""
    seen = {}
    monkeypatch.setattr(
        relaunch, "confirm_and_relaunch", lambda task, msg: seen.update(msg=msg)
    )

    relaunch.finish_change(
        None,
        "Installed <b>X</b>.",
        False,
        reason="heater_controller is already loaded",
    )

    assert "Installed <b>X</b>." in seen["msg"]
    assert "heater_controller is already loaded" in seen["msg"]


def test_relaunch_app_does_not_exec_when_exit_is_vetoed(monkeypatch):
    exec_calls = []
    monkeypatch.setattr(relaunch.os, "execvp", lambda *args: exec_calls.append(args))

    vetoed_app = SimpleNamespace(exit=lambda: False)
    relaunch.relaunch_app(vetoed_app)

    assert exec_calls == []

    allowed_app = SimpleNamespace(exit=lambda: True)
    relaunch.relaunch_app(allowed_app)

    assert len(exec_calls) == 1
