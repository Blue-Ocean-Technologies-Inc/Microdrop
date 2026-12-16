# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Constants of the DropBot self-test models. The test catalogue itself is in
``dropbot_controller.consts``."""

VOLTAGE_TEST = "test_voltage"
SHORTS_TEST = "test_shorts"
CALIBRATION_TEST = "test_on_board_feedback_calibration"
CHANNELS_TEST = "test_channels"

#: The measurement each plottable test is drawn from, in tab order; without
#: it there is nothing to plot.
PLOT_DATA_KEYS = {
    VOLTAGE_TEST: "measured_voltage",
    CALIBRATION_TEST: "c_measured",
    CHANNELS_TEST: "c",
}

#: Tests whose result lists the shorted channels.
SHORTS_RESULT_TESTS = (SHORTS_TEST, CHANNELS_TEST)
SHORTS_RESULT_KEY = "shorts"

#: The report formats by file suffix; the HTML one embeds the figures.
HTML_REPORT_SUFFIX = ".html"
MARKDOWN_REPORT_SUFFIX = ".md"

HISTORY_DEVICE_FOLDER = "DropBot"
