# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The peripheral proxy publishes its serial port when it connects."""

# Standard library imports.
import importlib
import sys
import threading
from types import ModuleType, SimpleNamespace

# Third-party imports.
import pytest

MODULE = "microdrop_utils.dramatiq_peripheral_serial_proxy"
CONNECTED = "ZStage/signals/connected"


class FakeSerialMonitor:
    """Connects as soon as it is started."""

    def __init__(self, port, baudrate):
        self.connected_event = threading.Event()
        self.disconnected_event = threading.Event()

    def start(self):
        self.connected_event.set()


def _module(name, **attributes):
    module = ModuleType(name)
    module.__dict__.update(attributes)

    return module


@pytest.fixture
def proxy_module(monkeypatch):
    """The proxy module on stand-ins for the board's driver and the magnet
    plugin, neither of which this repo carries."""
    stand_ins = [
        _module("mr_box_peripheral_board"),
        _module(
            "mr_box_peripheral_board.proxy",
            SerialProxy=type("SerialProxy", (), {"monitor": None}),
            BOARD_BAUDRATE=57600,
        ),
        _module("peripheral_controller"),
        _module(
            "peripheral_controller.consts",
            CONNECTED=CONNECTED,
            DISCONNECTED="ZStage/signals/disconnected",
        ),
        _module(
            "base_node_rpc",
            ser_async=SimpleNamespace(BaseNodeSerialMonitor=FakeSerialMonitor),
        ),
    ]

    for stand_in in stand_ins:
        monkeypatch.setitem(sys.modules, stand_in.__name__, stand_in)

    # Imported afresh on the stand-ins, and dropped again so that no other
    # test gets this copy, from the package's attribute either.
    package_name, _, attribute = MODULE.rpartition(".")
    package = importlib.import_module(package_name)
    monkeypatch.setattr(package, attribute, None, raising=False)
    real_module = sys.modules.pop(MODULE, None)

    yield importlib.import_module(MODULE)

    sys.modules.pop(MODULE, None)

    if real_module is not None:
        sys.modules[MODULE] = real_module


@pytest.mark.parametrize("port, message", [("COM7", "COM7"), (None, "")])
def test_connect_publishes_the_port(proxy_module, monkeypatch, port, message):
    published = []
    monkeypatch.setattr(
        proxy_module,
        "publish_message",
        lambda message, topic: published.append((topic, message)),
    )

    proxy = proxy_module.DramatiqPeripheralSerialProxy()
    proxy.connect(port=port, settling_time_s=0)

    assert published == [(CONNECTED, message)]
