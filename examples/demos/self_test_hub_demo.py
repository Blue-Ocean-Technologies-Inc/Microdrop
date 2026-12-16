# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Preview the self-test hub with simulated test results and progress.

Run with ``python -m examples.demos.self_test_hub_demo``; add ``--dropbot`` or
``--portable`` for that device's window.
"""

# Standard library imports.
import argparse
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

# Third-party imports.
from matplotlib.figure import Figure

# Enthought library imports.
from pyface.qt.QtWidgets import QApplication
from pyface.timer.api import CallbackTimer
from traits.api import Instance, Int, List, Str, observe

# Microdrop package imports.
from self_test_hub.consts import (
    HISTORY_SCHEMA_VERSION,
    OUTCOME_ERROR,
    OUTCOME_FAIL,
    OUTCOME_PASS,
    BaseSelfTestFinished,
    SelfTestProgress,
    SelfTestResult,
)
from self_test_hub.controllers.hub_controller import BaseSelfTestHubController
from self_test_hub.models.hub_model import BaseSelfTestHubModel
from self_test_hub.models.run_history import StoredRun, local_now, save_run
from self_test_hub.models.self_test_row import BaseSelfTestRow
from self_test_hub.tests.fake_provider import FakeSelfTestProvider
from self_test_hub.views.hub_view import build_self_tests_view

# Microdrop style imports.
from microdrop_style.helpers import style_app

VOLTAGE_TEST = "test_voltage"
CASE_DATA = (
    (VOLTAGE_TEST, "Output voltage sweep", "All six points within ±3 V."),
    ("test_supply", "Power supply", "Supply held at 12.1 V under load."),
    ("test_shorts", "Electrode shorts", "A short was flagged on channel 18."),
    ("test_channels", "Channel capacitance", "All channels responded to switching."),
    ("test_feedback", "Feedback calibration", "The reference reading timed out."),
    ("test_temperature", "Board temperature", "Board temperature was 27.4 °C."),
    ("test_heaters", "Heater sensors", "Both sensors were within 0.5 °C."),
    ("test_motors", "Motor position feedback", "Both axes returned to home."),
    ("test_interlock", "Safety interlock", "Output disabled when contact opened."),
)
TARGET_VOLTAGES = (40, 60, 80, 100, 125, 150)
MEASURED_VOLTAGES = (40.3, 59.8, 79.7, 100.5, 124.0, 149.1)


class DemoProvider(FakeSelfTestProvider):
    """Supply sample rows, a Markdown report and a voltage sweep."""

    #: A device catalogue to use in place of the sample rows.
    catalogue = List(Instance(BaseSelfTestRow))

    def make_rows(self):
        return list(self.catalogue) or [
            BaseSelfTestRow(name=name, title=title)
            for name, title, _detail in CASE_DATA
        ]

    def _plottable_tests_default(self):
        return [VOLTAGE_TEST]

    def draw_figure(self, name, result, view):
        figure = Figure(layout="constrained")
        axes = figure.add_subplot()
        axes.plot(TARGET_VOLTAGES, TARGET_VOLTAGES, "--", label="Target")
        axes.plot(TARGET_VOLTAGES, MEASURED_VOLTAGES, "o-", label="Measured")
        axes.set(xlabel="Target (V)", ylabel="Output (V)", title="Output voltage sweep")
        axes.legend()

        return figure

    def received_result(self, message):
        received = super().received_result(message)
        received["outcome"] = (
            OUTCOME_ERROR
            if message.error
            else (OUTCOME_PASS if message.verdict else OUTCOME_FAIL)
        )

        return received

    def format_report(self, results):
        lines = [
            "# Self-test report",
            "",
            "Simulated bench run on a reference test board.",
            "The output was disabled and the board returned to idle after the run.",
            "",
            "| Test | Outcome | Duration |",
            "| --- | --- | ---: |",
        ]
        for result in results.values():
            lines.append(
                f"| {result['title']} | {result['outcome']} | "
                f"{result['duration']:.1f} s |"
            )

        lines.extend(["", "## Measurements"])

        for name, result in results.items():
            lines.extend(["", f"### {result['title']}", "", result["detail"]])

            if name == VOLTAGE_TEST:
                lines.extend(
                    [
                        "",
                        "| Target (V) | Measured (V) |",
                        "| ---: | ---: |",
                        *(
                            f"| {target} | {measured:.1f} |"
                            for target, measured in zip(
                                TARGET_VOLTAGES, MEASURED_VOLTAGES, strict=True
                            )
                        ),
                    ]
                )

        return "\n".join(lines)


class DemoController(BaseSelfTestHubController):
    """Feed simulated events to the hub in place of publishing requests."""

    #: The tests in the current simulation, in run order.
    tests = List(Str)

    #: The index of the test awaiting its result.
    test_index = Int()

    #: Advance the simulation by one test per tick.
    run_timer = Instance(CallbackTimer)

    def _read_preflight(self):
        """Keep the simulated preflight local to the model."""

    @observe("model:preflight:start_button")
    def _start(self, event):
        if self.model.preflight.can_start:
            self._begin_run(self.model.start_run())

    def _begin_run(self, request):
        if request is None:
            return

        self.tests = request["tests"]
        self.test_index = 0
        self._show_current_test()
        self.run_timer = CallbackTimer(interval=0.65, callback=self._advance_run)
        self.run_timer.start()

    def _show_current_test(self):
        self.model.apply_progress(
            SelfTestProgress(
                run_id=self.model.run_id,
                phase="start",
                index=self.test_index,
                total=len(self.tests),
                name=self.tests[self.test_index],
            )
        )

    def _advance_run(self):
        result = self._sample_result(self.model.run_id, self.tests[self.test_index])
        self.model.apply_result(result)
        self.test_index += 1
        self.model.progress = round(100 * self.test_index / len(self.tests))

        if self.test_index == len(self.tests):
            self._finish_run()
        else:
            self._show_current_test()

    @observe("model:abort_button")
    def _abort(self, event):
        if self.model.running:
            self._finish_run(cancelled=True)

    def _finish_run(self, cancelled=False):
        if self.run_timer is not None:
            self.run_timer.stop()
            self.run_timer = None

        self.model.apply_finished(
            BaseSelfTestFinished(
                run_id=self.model.run_id,
                cancelled=cancelled,
                restore_note="simulation complete",
            )
        )

    def _sample_result(self, run_id, name):
        index, row = next(
            (index, row)
            for index, row in enumerate(self.model.rows)
            if row.name == name
        )
        case = next((case for case in CASE_DATA if case[0] == name), None)
        detail = case[2] if case else "The simulated board returned a valid response."
        verdict = index != 2
        error = "Reference reading timed out" if index == 4 else ""
        duration = 0.8 + (index * 7 % 13) * 0.9
        data = {"detail": detail, "duration": duration}
        result = SelfTestResult(
            run_id=run_id,
            name=name,
            title=row.title,
            verdict=None if error else verdict,
            duration=duration,
            error=error,
            result=data,
        )
        return result

    def seed_results(self):
        names = self.model.all_test_names()

        for days, count, cancelled in ((5, 3, False), (2, 5, True), (1, 7, False)):
            run_id = f"sample-{days}"
            messages = [self._sample_result(run_id, name) for name in names[:count]]
            started = local_now() - timedelta(days=days)
            run = StoredRun(
                schema_version=HISTORY_SCHEMA_VERSION,
                run_id=run_id,
                started=started,
                finished=started + timedelta(seconds=54),
                requested_tests=names[:count],
                run_all=False,
                test_kwargs={},
                cancelled=cancelled,
                error="",
                restore_note="simulation complete",
                summary="Simulated self-test run",
                partial=False,
                results=messages,
                device=self.model.provider.history_device_id(
                    {message.name: message.result for message in messages}
                ),
            )
            save_run(self.model.history.root(), run)

        self.model.show_history = True
        self.model.history.refresh()

        if self.model.history.rows:
            self.model.history.selected = [self.model.history.rows[0]]


class DropbotDemoController(DemoController):
    """Feed the DropBot window results shaped like the driver's."""

    def _sample_result(self, run_id, name):
        # Imported here: the other demos run without the DropBot packages.
        from dropbot_tools_menu.tests.simulated_results import result_message

        return result_message(run_id, name)


def _dropbot_demo(view_id):
    from dropbot_tools_menu.self_tests.models.self_tests_model import (
        DropbotSelfTestHubModel,
    )
    from dropbot_tools_menu.self_tests.views.self_tests_view import (
        build_dropbot_self_tests_view,
    )

    model = DropbotSelfTestHubModel()
    model.preflight.chip_inserted = True
    view = build_dropbot_self_tests_view(view_id=f"{view_id}.dropbot")

    return model, view


def _portable_demo(view_id):
    from portable_dropbot_self_tests.models.self_test_provider import (
        PortableSelfTestProvider,
    )
    from portable_dropbot_self_tests.models.self_tests_model import SelfTestHubModel
    from portable_dropbot_self_tests.views.self_tests_view import (
        build_portable_self_tests_view,
    )

    class DemoPortableModel(SelfTestHubModel):
        def _take_device_state(self, message):
            """Keep the sample calibration state independent of the run."""

    provider = DemoProvider(catalogue=PortableSelfTestProvider().make_rows())
    model = DemoPortableModel(provider=provider, unsaved=["calibration"])
    model.preflight.trait_set(
        tray_in=True, pads_pressed=True, chip_on_pad_mask=1, board_detected=True
    )
    view = build_portable_self_tests_view(view_id=f"{view_id}.portable")

    return model, view


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    device = parser.add_mutually_exclusive_group()
    device.add_argument("--portable", action="store_true", help="Use the portable hub.")
    device.add_argument(
        "--dropbot", action="store_true", help="Use the DropBot window."
    )
    args = parser.parse_args()
    view_id = "examples.demos.self_test_hub_demo"

    app = QApplication.instance() or QApplication([])
    style_app(app)
    controller_class = DemoController

    if args.dropbot:
        model, view = _dropbot_demo(view_id)
        controller_class = DropbotDemoController

    elif args.portable:
        try:
            model, view = _portable_demo(view_id)
        except ImportError as exc:
            print(f"Portable demo requires the dropbot_portable driver ({exc}).")

            return 1

    else:
        model = BaseSelfTestHubModel(provider=DemoProvider())
        view = build_self_tests_view(
            title="Self Tests Demo",
            intro=(
                "Select one or more tests and click Run selected, or click Run all. "
                "Verify the pre-flight check and click Start to simulate the run."
            ),
            view_id=view_id,
        )

    controller = controller_class(model=model, panel_view=view)
    with TemporaryDirectory(prefix="microdrop-self-test-demo-") as folder:
        model.history.root_override = Path(folder)
        controller.seed_results()
        controller.open_panel()

        return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
