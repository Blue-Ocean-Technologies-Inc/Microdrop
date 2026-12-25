# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""One stopped run waiting to be written, holding everything its files
need, so a newer run on the same controller cannot replace any of it."""

# Standard library imports.
import threading

# Enthought library imports.
from traits.api import Any, Bool, Callable, Float, HasTraits, Instance, Str

# Microdrop package imports.
from pluggable_protocol_tree.services.logging.ingestion import LoggingIngestion


class StoppedRun(HasTraits):
    """What the flush scheduler receives: call ``flush`` once, after
    ``settling_time_s``."""

    ingestion = Instance(LoggingIngestion)

    #: The run's LoggingDeviceContext.
    device_context = Any()

    #: Names the data files.
    start_time = Str()

    generate_report = Bool(True)

    #: How long late messages are still accepted before the files are written.
    settling_time_s = Float(0.0)

    #: () -> None : write the files now; does nothing the second time.
    flush = Callable()

    #: True once a thread took on writing the files.
    claimed = Bool(False)

    #: Set once the files are written, or could not be.
    written = Instance(threading.Event, ())
