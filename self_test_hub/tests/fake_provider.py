# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A provider of two made-up tests, so the shared hub runs without a device,
its driver or a message broker."""

# Standard library imports.
from pathlib import Path

# Third-party imports.
from matplotlib.figure import Figure

# Enthought library imports.
from traits.api import HasTraits, Instance, List, Str, Tuple, provides

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher

# Local imports.
from ..consts import (
    BaseSelfTestRunRequest,
    SelfTestAbortRequest,
    self_test_abort_topic,
    self_test_preflight_read_topic,
    self_test_run_topic,
)
from ..interfaces.i_self_test_provider import ISelfTestProvider
from ..models.self_test_row import BaseSelfTestRow

FAKE_DEVICE = "fake_device"

#: A test with a figure, and one without.
PLOTTED_TEST = "test_plotted"
PLAIN_TEST = "test_plain"

TITLES = {PLOTTED_TEST: "Plotted", PLAIN_TEST: "Plain"}


class RecordingPublisher(ValidatedTopicPublisher):
    """Validates like the real publisher, but keeps the messages."""

    #: The validated messages, in publishing order.
    published = List()

    def publish(self, payload, **options):
        self.published.append(self.validator_class.model_validate(payload))


@provides(ISelfTestProvider)
class FakeSelfTestProvider(HasTraits):
    """Two tests whose results pass through with their title added."""

    #: Records the run requests.
    run_publisher = Instance(ValidatedTopicPublisher)

    #: Records the abort requests.
    abort_publisher = Instance(ValidatedTopicPublisher)

    preflight_read_topic = Str(self_test_preflight_read_topic(FAKE_DEVICE))

    history_device_folder = Str(FAKE_DEVICE)

    report_formats = List(Tuple(Str, Str), [("Markdown", "*.md")])

    plottable_tests = List(Str, [PLOTTED_TEST])

    def _run_publisher_default(self):
        return RecordingPublisher(
            topic=self_test_run_topic(FAKE_DEVICE),
            validator_class=BaseSelfTestRunRequest,
        )

    def _abort_publisher_default(self):
        return RecordingPublisher(
            topic=self_test_abort_topic(FAKE_DEVICE),
            validator_class=SelfTestAbortRequest,
        )

    def history_device_id(self, results):
        return ""

    def make_rows(self):
        return [BaseSelfTestRow(name=name, title=TITLES[name]) for name in TITLES]

    def plot_view_labels(self, name):
        return {}

    def has_plot_views(self, name, result):
        return False

    def draw_figure(self, name, result, view):
        return Figure()

    def received_result(self, message):
        return {**message.result, "title": message.title}

    def format_report(self, results):
        return "\n".join(f"# {result['title']}" for result in results.values())

    def save_report(self, results, path):
        target = Path(path)
        target.write_text(self.format_report(results), encoding="utf-8")

        return target, str(target)
