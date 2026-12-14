# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for PluginJobsModel FIFO queue and notification card payloads."""

# Standard library imports.
import logging
import threading
from types import SimpleNamespace

# Enthought library imports.
from traits.api import HasTraits, Instance, List, observe

# Microdrop package imports.
from notifications.consts import (
    CATEGORY_PLUGINS,
    SEVERITY_ERROR,
    SEVERITY_INFO,
    SEVERITY_SUCCESS,
    NotificationMessage,
)
from plugin_management import job_runner
from plugin_management.consts import PKG, PLUGIN_CHANNEL_URL, PLUGIN_JOBS_CATEGORY_ID
from plugin_management.errors import (
    ChannelAccessError,
    ChannelNotFoundError,
    InstallError,
)
from plugin_management.job_cards import (
    PluginJobCard,
    channel_display_name,
    install_success_detail,
    short_error_cause,
    uninstall_success_detail,
)
from plugin_management.job_runner import PluginJobRunner, confirm_exit_while_jobs_busy
from plugin_management.jobs_model import PluginJobsModel
from plugin_management.package_installer import EnvChangeResult
from plugin_management.update_model import UpdateDialogModel, UpdateReport

# Microdrop utils imports.
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE


def _manual_dispatcher():
    """Collect GUI-thread dispatches so tests run them deterministically."""
    pending = []
    cond = threading.Condition()

    def dispatch(fn, *args, **kwargs):
        with cond:
            pending.append((fn, args, kwargs))
            cond.notify()

    def drain_one(timeout=2.0):
        with cond:
            assert cond.wait_for(lambda: bool(pending), timeout), (
                "timed out waiting for GUI dispatch"
            )
            fn, args, kwargs = pending.pop(0)

        fn(*args, **kwargs)

    return dispatch, pending, drain_one


def test_fifo_order_and_non_overlapping_execution():
    dispatch, _pending, drain_one = _manual_dispatcher()
    model = PluginJobsModel(dispatch=dispatch)

    started = []
    finished = []
    gate = threading.Event()
    overlap = False
    active = 0
    lock = threading.Lock()

    def make_work(name, wait_gate=False):
        def work():
            nonlocal active, overlap

            with lock:
                active += 1

                if active > 1:
                    overlap = True

            started.append(name)

            if wait_gate:
                assert gate.wait(2.0)

            with lock:
                active -= 1

            return f"ok:{name}"

        return work

    model.submit(
        "Installing Heater 2.1…",
        make_work("first", wait_gate=True),
        on_success=lambda r: finished.append(r),
    )
    model.submit(
        "Installing Magnet 1.0…",
        make_work("second"),
        on_success=lambda r: finished.append(r),
    )

    assert model.busy is True
    assert model.current_label == "Installing Heater 2.1…"
    assert model.pending_count == 1
    assert model.status_text == "Installing Heater 2.1… (1 more queued)"

    gate.set()
    drain_one()

    assert model.busy is True
    assert model.current_label == "Installing Magnet 1.0…"
    assert model.pending_count == 0
    assert model.status_text == "Installing Magnet 1.0…"

    drain_one()

    assert overlap is False
    assert started == ["first", "second"]
    assert finished == ["ok:first", "ok:second"]
    assert model.busy is False
    assert model.current_label == ""
    assert model.pending_count == 0
    assert model.status_text == ""


def test_traits_are_only_mutated_on_gui_thread():
    dispatch, pending, drain_one = _manual_dispatcher()
    model = PluginJobsModel(dispatch=dispatch)
    done = threading.Event()

    def work():
        done.set()

        return "value"

    model.submit("Installing Heater…", work)
    assert done.wait(2.0)
    model._queue.join()

    # Worker finished, but GUI dispatch has not run yet: traits stay busy.
    assert model.busy is True
    assert len(pending) == 1

    class _Listener(HasTraits):
        jobs = Instance(PluginJobsModel)
        events = List()

        @observe("jobs:completed")
        def _on_completed(self, event):
            self.events.append(event.new)

    listener = _Listener(jobs=model)

    drain_one()

    assert model.busy is False
    assert len(listener.events) == 1
    assert listener.events[0].label == "Installing Heater…"
    assert listener.events[0].succeeded is True
    assert listener.events[0].result == "value"


def test_worker_survives_exception_and_logs_error(caplog):
    dispatch, _pending, drain_one = _manual_dispatcher()
    model = PluginJobsModel(dispatch=dispatch)

    errors = []
    successes = []

    def bad_work():
        raise InstallError("pixi exploded")

    def good_work():
        return "recovered"

    with caplog.at_level(logging.ERROR):
        model.submit(
            "Installing Broken…",
            bad_work,
            on_error=lambda e: errors.append(e),
        )
        model.submit(
            "Installing Good…",
            good_work,
            on_success=lambda r: successes.append(r),
        )

        drain_one()
        drain_one()

    assert len(errors) == 1
    assert isinstance(errors[0], InstallError)
    assert successes == ["recovered"]
    assert model.busy is False
    assert "pixi exploded" in caplog.text


def test_card_payloads_update_in_place_and_validate():
    posted = []
    card = PluginJobCard(post_notification=posted.append)

    card.post_running("Installing Heater 2.1", channel_display_name(PLUGIN_CHANNEL_URL))
    card.post_success("Heater 2.1 installed", install_success_detail(True))

    assert len(posted) == 2

    running, done = posted

    assert running["thread_id"] == done["thread_id"]
    assert running["severity"] == SEVERITY_INFO
    assert running["pop_up"] is False
    assert running["needs_attention"] is False
    assert running["detail"] == "MicroDrop"
    assert running["origin"] == SESSION_LISTENER_QUEUE
    assert running["category"] == CATEGORY_PLUGINS
    assert running["category_id"] == PLUGIN_JOBS_CATEGORY_ID
    assert running["source"] == PKG

    assert done["severity"] == SEVERITY_SUCCESS
    assert done["pop_up"] is True
    assert done["needs_attention"] is False
    assert done["detail"] == "Enabled and ready to use."

    for payload in posted:
        NotificationMessage.model_validate(payload)


def test_failure_card_error_formatting():
    posted = []
    card = PluginJobCard(post_notification=posted.append)

    access_err = ChannelAccessError(
        "prefix.dev refused the saved sign-in for the lab channel.", 401
    )
    card.post_failure("Heater installation failed", access_err)

    not_found_err = ChannelNotFoundError("No channel found at https://prefix.dev/bad.")
    card.post_failure("Heater installation failed", not_found_err)

    long_err = InstallError("first line of failure\n" + "x" * 500)
    card.post_failure("Heater installation failed", long_err)

    assert posted[0]["severity"] == SEVERITY_ERROR
    assert posted[0]["needs_attention"] is True
    assert posted[0]["detail"] == str(access_err)
    assert posted[1]["detail"] == str(not_found_err)
    assert posted[2]["detail"] == "first line of failure"
    assert len(short_error_cause(InstallError("a" * 300))) <= 200
    assert "Relaunch MicroDrop" in install_success_detail(False, "numpy upgraded")
    assert "numpy upgraded" in install_success_detail(False, "numpy upgraded")
    assert uninstall_success_detail(True) == "Removed and unloaded."


def test_dialog_model_mirrors_jobs_busy_and_status_text():
    dispatch, _pending, drain_one = _manual_dispatcher()
    jobs = PluginJobsModel(dispatch=dispatch)
    dialog_model = UpdateDialogModel(report=UpdateReport(), jobs=jobs)

    assert dialog_model.busy is False
    assert dialog_model.status_text == ""

    jobs.submit("Installing Heater 2.1…", lambda: None)

    assert dialog_model.busy is True
    assert dialog_model.status_text == "Installing Heater 2.1…"

    drain_one()

    assert dialog_model.busy is False
    assert dialog_model.status_text == ""


def test_next_job_waits_for_previous_finish_and_runs_prepare_before_work():
    dispatch, _pending, drain_one = _manual_dispatcher()
    model = PluginJobsModel(dispatch=dispatch)
    events = []

    model.submit(
        "Job 1",
        lambda: events.append("work1"),
        prepare=lambda: events.append("prepare1"),
        on_success=lambda _r: events.append("finish1"),
    )
    model.submit(
        "Job 2",
        lambda: events.append("work2"),
        prepare=lambda: events.append("prepare2"),
        on_success=lambda _r: events.append("finish2"),
    )

    drain_one()  # prepare1
    drain_one()  # finish1
    drain_one()  # prepare2
    drain_one()  # finish2

    assert events == [
        "prepare1",
        "work1",
        "finish1",
        "prepare2",
        "work2",
        "finish2",
    ]


def test_prepare_exception_skips_work_and_calls_on_error():
    dispatch, _pending, drain_one = _manual_dispatcher()
    model = PluginJobsModel(dispatch=dispatch)
    ran_work = []
    errors = []

    def bad_prepare():
        raise RuntimeError("unload failed")

    model.submit(
        "Job",
        lambda: ran_work.append(True),
        prepare=bad_prepare,
        on_error=errors.append,
    )

    drain_one()  # prepare
    drain_one()  # finish

    assert ran_work == []
    assert len(errors) == 1
    assert "unload failed" in str(errors[0])


def test_shutdown_drops_queued_jobs_refuses_new_work_and_unblocks_worker(caplog):
    dispatch, _pending, _drain_one = _manual_dispatcher()
    model = PluginJobsModel(dispatch=dispatch)
    started_first = threading.Event()
    release_first = threading.Event()
    started_second = []

    def first_work():
        started_first.set()
        release_first.wait(2.0)

    assert model.submit("First job", first_work) is True
    assert started_first.wait(2.0)
    assert model.submit("Second job", lambda: started_second.append(True)) is True

    with caplog.at_level(logging.WARNING):
        model.shutdown()
        assert model.submit("Third job", lambda: None) is False

    release_first.set()
    model._worker.join(timeout=2.0)

    assert not model._worker.is_alive()
    assert started_second == []
    assert "Second job" in caplog.text
    assert "Third job" in caplog.text


def test_shutdown_unblocks_worker_waiting_on_gui_finish():
    dispatch, _pending, _drain_one = _manual_dispatcher()
    model = PluginJobsModel(dispatch=dispatch)
    done = threading.Event()

    def work():
        done.set()

    model.submit("Job", work)
    assert done.wait(2.0)
    model._queue.join()

    # Worker is now blocked waiting for _finish_job on a dead GUI thread.
    model.shutdown()
    model._worker.join(timeout=2.0)

    assert not model._worker.is_alive()


def test_reassigning_jobs_syncs_and_clears_without_trait_error():
    dispatch, _pending, _drain_one = _manual_dispatcher()
    busy_jobs = PluginJobsModel(dispatch=dispatch)
    busy_jobs.busy = True
    busy_jobs.status_text = "Installing Heater…"

    dialog_model = UpdateDialogModel(report=UpdateReport(), jobs=busy_jobs)
    assert dialog_model.busy is True
    assert dialog_model.status_text == "Installing Heater…"

    dialog_model.jobs = None
    assert dialog_model.busy is False
    assert dialog_model.status_text == ""

    dialog_model.jobs = busy_jobs
    assert dialog_model.busy is True
    assert dialog_model.status_text == "Installing Heater…"


def test_partial_bulk_update_keeps_relaunch_notes():
    dispatch, _pending, drain_one = _manual_dispatcher()
    jobs = PluginJobsModel(dispatch=dispatch)
    cards = []
    runner = PluginJobRunner(jobs=jobs, post_notification=cards.append)

    updates = [("alpha", "1.0", "2.0"), ("beta", "1.0", "2.0")]

    def work():
        return (
            [
                (
                    "alpha",
                    EnvChangeResult(name="alpha", diff=None, requires_relaunch=True),
                )
            ],
            [("beta", "network error")],
        )

    runner.submit_bulk_update(updates, work=work)
    drain_one()  # prepare
    drain_one()  # finish

    final = cards[-1]
    assert final["title"] == "Updated 1 of 2 plugins"
    assert "beta: network error" in final["detail"]
    assert "Relaunch MicroDrop" in final["detail"]
    assert "alpha:" in final["detail"]


def test_job_waits_for_and_holds_environment_lock():
    from microdrop_utils import environment_lock

    dispatch, _pending, drain_one = _manual_dispatcher()
    jobs = PluginJobsModel(dispatch=dispatch)
    work_started = threading.Event()
    busy_states = []

    assert environment_lock.try_acquire() is True

    try:
        jobs.submit(
            "Locked job",
            lambda: (
                work_started.set(),
                busy_states.append(environment_lock.is_busy()),
            ),
            prepare=lambda: busy_states.append(environment_lock.is_busy()),
            on_success=lambda _r: busy_states.append(environment_lock.is_busy()),
        )
        assert not work_started.wait(0.05)
    finally:
        environment_lock.release()

    drain_one()  # prepare (lock held)
    assert work_started.wait(2.0)
    assert environment_lock.is_busy() is True
    drain_one()  # finish (lock still held until finish returns)
    jobs.shutdown()
    jobs._worker.join(timeout=2.0)

    assert busy_states == [True, True, True]
    assert environment_lock.is_busy() is False


def test_confirm_exit_while_jobs_busy_keeps_queue_alive(monkeypatch):
    dispatch, _pending, _drain_one = _manual_dispatcher()
    jobs = PluginJobsModel(dispatch=dispatch)
    jobs.busy = True
    app = SimpleNamespace(windows=[object()], _explicit_exit=False)

    monkeypatch.setattr(job_runner, "confirm", lambda **kw: job_runner.YES)
    event = SimpleNamespace(veto=False)

    confirm_exit_while_jobs_busy(app, jobs, event)

    assert event.veto is False
    assert not jobs._stopped.is_set()

    monkeypatch.setattr(job_runner, "confirm", lambda **kw: "no")
    vetoed = SimpleNamespace(veto=False)

    confirm_exit_while_jobs_busy(app, jobs, vetoed)

    assert vetoed.veto is True
    assert not jobs._stopped.is_set()


def test_runner_skips_running_card_when_submit_refused(caplog):
    dispatch, _pending, _drain_one = _manual_dispatcher()
    jobs = PluginJobsModel(dispatch=dispatch)
    jobs.shutdown()

    cards = []
    runner = PluginJobRunner(jobs=jobs, post_notification=cards.append)

    with caplog.at_level(logging.WARNING):
        accepted = runner.submit_install(
            "heater", "1.0", PLUGIN_CHANNEL_URL, work=lambda: None
        )

    assert accepted is False
    assert cards == []
    assert "not queued" in caplog.text


def test_relaunch_prompt_runs_after_finish_releases_environment_lock():
    from microdrop_utils import environment_lock

    dispatch, _pending, drain_one = _manual_dispatcher()
    jobs = PluginJobsModel(dispatch=dispatch)
    cards = []
    prompts = []
    runner = PluginJobRunner(jobs=jobs, post_notification=cards.append)

    def on_relaunch(msg, reason):
        prompts.append((msg, reason, environment_lock.is_busy()))

    runner.submit_install(
        "heater",
        "1.0",
        PLUGIN_CHANNEL_URL,
        work=lambda: EnvChangeResult(name="heater", diff=None, requires_relaunch=True),
        on_relaunch_needed=on_relaunch,
    )

    # First dispatch is _finish_job: posts the final card, schedules relaunch.
    drain_one()
    assert len(cards) == 2
    assert prompts == []

    # Worker unblocks from finished event and releases the environment lock.
    jobs.shutdown()
    jobs._worker.join(timeout=2.0)
    assert environment_lock.is_busy() is False

    # Deferred relaunch prompt runs with the environment lock already released.
    drain_one()
    assert len(prompts) == 1
    assert prompts[0][2] is False


def test_worker_survives_dispatch_failure_and_keeps_processing(caplog):
    from microdrop_utils import environment_lock

    real_dispatch, _pending, drain_one = _manual_dispatcher()
    fail_remaining = [2]

    def flaky_dispatch(fn, *args, **kwargs):
        if fail_remaining[0] > 0:
            fail_remaining[0] -= 1
            raise RuntimeError("GUI unavailable")

        real_dispatch(fn, *args, **kwargs)

    model = PluginJobsModel(dispatch=flaky_dispatch)
    succeeded = []
    skipped_work = []

    with caplog.at_level(logging.ERROR):
        model.submit(
            "Prepare dispatch fails",
            lambda: skipped_work.append(True),
            prepare=lambda: None,
        )
        model.submit("Finish dispatch fails", lambda: "done")
        model.submit(
            "Recovered job",
            lambda: "ok",
            on_success=succeeded.append,
        )

        drain_one()
        model._queue.join()

    assert model._worker.is_alive()
    assert skipped_work == []
    assert succeeded == ["ok"]
    assert "Failed to dispatch plugin job prepare" in caplog.text
    assert "Failed to dispatch plugin job finish" in caplog.text

    model.shutdown()
    model._worker.join(timeout=2.0)
    assert environment_lock.is_busy() is False
