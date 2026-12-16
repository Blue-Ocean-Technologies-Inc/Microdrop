# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""What a device tells the shared self-test hub about its tests."""

# Enthought library imports.
from traits.api import Instance, Interface, List, Str, Tuple

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher


class ISelfTestProvider(Interface):
    """A device's test catalogue, figures, reports and request topics.

    Stateless: board state and its buttons belong to the device's own model
    subclasses. Creating a provider must stay cheap, so import the device's
    driver inside the methods that need it.
    """

    #: Publishes the device's run request.
    run_publisher = Instance(ValidatedTopicPublisher)

    #: Publishes a SelfTestAbortRequest.
    abort_publisher = Instance(ValidatedTopicPublisher)

    #: Topic of the preflight read (an empty message).
    preflight_read_topic = Str()

    #: Directory name under the user data folder's Self-Tests directory.
    history_device_folder = Str()

    #: (description, pattern) formats; the first is used for automatic saves.
    report_formats = List(Tuple(Str, Str))

    #: Names of the tests that have a figure, in tab order.
    plottable_tests = List(Str)

    def history_device_id(self, results):
        """Optionally identify the device from shaped results, or return empty."""

    def make_rows(self):
        """New table rows (BaseSelfTestRow), one per test, in run order."""

    def plot_view_labels(self, name):
        """Figure view choices of test ``name`` as EnumEditor values, the
        default first; empty when it has a single figure."""

    def has_plot_views(self, name, result):
        """Whether ``result`` carries the data of the alternative views."""

    def draw_figure(self, name, result, view):
        """A new pyplot-free matplotlib Figure of ``result``, or None when
        it has none (e.g. an error). ``view`` is a ``plot_view_labels`` key,
        empty for a test with a single figure."""

    def received_result(self, message):
        """The result dict the hub stores, reports and plots for a
        SelfTestResult ``message``, as the device's formatters expect it,
        e.g. with NaN restored from the JSON nulls and the message's error
        and timing folded in."""

    def format_report(self, results):
        """The report of ``results`` (by test name, errored tests included)
        as Markdown. The hub displays Markdown; a device without a Markdown
        report writes a formatter in its provider."""

    def save_report(self, results, path):
        """Write the report of ``results`` in the format of ``path``'s
        suffix, overwriting it; return the path written and a description
        of what was saved."""
