# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Constants of the self-test hub's models: the vendor test names the hub
gives parameters or figures to, the parameter bounds, and the words the
panel shows. The test catalogue itself (order, titles, pad needs, default
repeats) comes from ``dropbot_portable.self_test``, and the outcome words
and output views from ``self_test_hub.consts``."""

# Microdrop package imports.
from self_test_hub.consts import OUTCOME_ERROR as OUTCOME_ERROR
from self_test_hub.consts import OUTCOME_FAIL as OUTCOME_FAIL
from self_test_hub.consts import OUTCOME_INFO_DONE as OUTCOME_INFO_DONE
from self_test_hub.consts import OUTCOME_NO_VERDICT as OUTCOME_NO_VERDICT
from self_test_hub.consts import OUTCOME_NONE as OUTCOME_NONE
from self_test_hub.consts import OUTCOME_NOT_RUN as OUTCOME_NOT_RUN
from self_test_hub.consts import OUTCOME_PASS as OUTCOME_PASS
from self_test_hub.consts import OUTCOME_QUEUED as OUTCOME_QUEUED
from self_test_hub.consts import OUTCOME_RUNNING as OUTCOME_RUNNING
from self_test_hub.consts import OUTCOME_STOPPED as OUTCOME_STOPPED
from self_test_hub.consts import OUTPUT_VIEW_PLOTS as OUTPUT_VIEW_PLOTS
from self_test_hub.consts import OUTPUT_VIEW_REPORT as OUTPUT_VIEW_REPORT

# Local imports.
from ..consts import UNSAVED_CALIBRATION, UNSAVED_TARE

VOLTAGE_TEST = "test_voltage"
CALIBRATION_TEST = "test_on_board_feedback_calibration"
CHANNELS_TEST = "test_channels"
HEATERS_TEST = "test_heaters"
MOTORS_TEST = "test_motors"

#: Tests that collect information only, so "no verdict" is their normal end.
INFO_TESTS = ("system_info", "test_system_metrics", "test_boards")

# Parameter bounds, as the vendor's self-test tab sets its spin boxes (the
# run time grows linearly with the repeat counts).
VOLTAGE_POINTS_BOUNDS = (2, 20)
CALIBRATION_REPLICATES_BOUNDS = (1, 50)
CHANNELS_REPLICATES_BOUNDS = (1, 20)
CHANNELS_THRESHOLD_PF_BOUNDS = (0.5, 100.0)
CALIBRATION_MIN_COUNTS_BOUNDS = (1.0, 2000.0)
CALIBRATION_MAX_RAIL_PCT_BOUNDS = (0.0, 50.0)

#: The pads label of a test, keyed by the vendor's TEST_PADS values.
PADS_LABELS = {"any": "either", "up": "up", "down": "pressed"}

#: How the panel names each RAM-only calibration part.
UNSAVED_PART_LABELS = {
    UNSAVED_CALIBRATION: "feedback-cap calibration",
    UNSAVED_TARE: "electrode tare (STATUS chip_cap baseline)",
}

#: Figure views of the tests that have more than one, as EnumEditor values
#: (the "N:" prefixes order the choices). The first is the default.
PLOT_VIEW_LABELS = {
    CHANNELS_TEST: {
        "calibrated": "1:Corrected (baseline removed)",
        "raw": "2:Raw (firmware value)",
    },
    CALIBRATION_TEST: {
        "all": "1:All tested points",
        "valid": "2:Valid points only",
        "raw": "3:Raw (none not subtracted)",
    },
}

#: The figure view of a test with a single figure.
DEFAULT_PLOT_VIEW = "calibrated"

#: The backend's refusal reason for a request while disconnected; a preflight
#: reply carrying it pauses the polling.
PREFLIGHT_DISCONNECTED_ERROR = "Portable Dropbot is disconnected"

#: Report files saved as Markdown; any other suffix gets the HTML report.
MARKDOWN_REPORT_SUFFIXES = (".md", ".markdown", ".txt")
