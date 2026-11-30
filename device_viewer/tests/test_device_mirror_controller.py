# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""DeviceMirrorController never loads a device twice: its own messages and
content it already shows are skipped, including duplicates queued behind a
load, so mirrored loads cannot bounce between viewers."""

# Standard library imports.
import json
import uuid

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import UUID, HasTraits, provides

# Microdrop package imports.
from device_viewer.controllers import device_mirror_controller
from device_viewer.controllers.device_mirror_controller import DeviceMirrorController
from device_viewer.interfaces.i_main_model import IDeviceViewMainModel
from device_viewer.services.svg_persistence_service import SvgPersistenceService

# Microdrop utils imports.
from microdrop_utils.file_handler import file_sha256
from microdrop_utils.mirror_peer import MirrorPeerCheck


@provides(IDeviceViewMainModel)
class _Model(HasTraits):
    uuid = UUID(can_init=True)


class _QueuedGui:
    """Holds ``invoke_later`` calls until the test runs them, like the GUI
    thread's event queue does behind a load."""

    def __init__(self):
        self.queued = []

    def invoke_later(self, callable_, *args):
        self.queued.append((callable_, args))

    def run_all(self):
        queued, self.queued = self.queued, []

        for callable_, args in queued:
            callable_(*args)


@pytest.fixture
def gui(monkeypatch):
    queued_gui = _QueuedGui()
    monkeypatch.setattr(device_mirror_controller, "GUI", queued_gui)
    monkeypatch.setattr(device_mirror_controller, "joined_file_transfer", lambda: None)

    return queued_gui


@pytest.fixture
def devices(tmp_path):
    first = tmp_path / "first.svg"
    second = tmp_path / "second.svg"
    first.write_text("<svg id='first'/>")
    second.write_text("<svg id='second'/>")

    return first, second


@pytest.fixture
def controller(devices):
    persistence = SvgPersistenceService(loaded_path=str(devices[0]))
    applied = []

    def apply_device(path):
        # Stands in for the pane's load: the loaded device changes.
        applied.append(path)
        persistence.loaded_path = path

    mirror = DeviceMirrorController(
        model=_Model(uuid=uuid.uuid4()),
        svg_persistence=persistence,
        apply_device=apply_device,
    )
    mirror.applied = applied

    return mirror


def _message(path, origin):
    return json.dumps(
        {
            "origin": str(origin),
            "file_name": path.name,
            "sha256": file_sha256(path),
            "path": str(path),
        }
    )


def test_own_message_is_ignored(controller, devices, gui):
    controller.receive_device(_message(devices[1], controller.model.uuid))
    gui.run_all()

    assert controller.applied == []


def test_content_already_loaded_is_skipped(controller, devices, gui):
    controller.receive_device(_message(devices[0], uuid.uuid4()))
    gui.run_all()

    assert controller.applied == []


def test_new_content_loads_once(controller, devices, gui):
    message = _message(devices[1], uuid.uuid4())

    controller.receive_device(message)
    gui.run_all()
    controller.receive_device(message)
    gui.run_all()

    assert controller.applied == [str(devices[1])]


def test_duplicates_queued_behind_a_load_apply_once(controller, devices, gui):
    message = _message(devices[1], uuid.uuid4())

    controller.receive_device(message)
    controller.receive_device(message)
    gui.run_all()

    assert controller.applied == [str(devices[1])]


#: Names another machine could send that would leave the joined laptop's
#: device cache.
UNSAFE_FILE_NAMES = [r"..\..\x.svg", r"C:\x.svg", "/etc/x.svg", "a/../b.svg"]


@pytest.mark.parametrize("file_name", UNSAFE_FILE_NAMES)
def test_unsafe_file_name_is_refused_before_any_copy(
    controller, gui, monkeypatch, file_name
):
    fetched = []

    class _Transfer:
        def fetch(self, remote_path, sha256, local_path=None, on_progress=None):
            fetched.append(remote_path)

    monkeypatch.setattr(
        device_mirror_controller, "joined_file_transfer", lambda: _Transfer()
    )
    message = json.dumps(
        {
            "origin": str(uuid.uuid4()),
            "file_name": file_name,
            "sha256": "0" * 64,
            "path": f"/home/pi/devices/{file_name}",
        }
    )

    controller.receive_device(message)
    gui.run_all()

    assert fetched == []
    assert controller.applied == []


@pytest.mark.parametrize(
    "path", ["devices/x.svg", "/home/pi/../../x.svg", r"C:\devices\..\x.svg"]
)
def test_relative_or_climbing_path_is_refused(controller, gui, path):
    message = json.dumps(
        {
            "origin": str(uuid.uuid4()),
            "file_name": "x.svg",
            "sha256": "0" * 64,
            "path": path,
        }
    )

    controller.receive_device(message)
    gui.run_all()

    assert controller.applied == []


# -------------------------------------------------------------- sending


@pytest.fixture
def sent(monkeypatch):
    messages = []
    monkeypatch.setattr(
        device_mirror_controller.device_mirror_publisher,
        "publish",
        lambda message, **_: messages.append(message),
    )

    return messages


@pytest.fixture
def hashes(monkeypatch):
    """Count the device files hashed while sending."""
    hashed = []

    def _counting_sha256(path):
        hashed.append(path)

        return file_sha256(path)

    monkeypatch.setattr(device_mirror_controller, "file_sha256", _counting_sha256)

    return hashed


def test_nothing_hashed_or_sent_when_nobody_mirrors(
    controller, devices, gui, sent, hashes
):
    controller.peer_check = MirrorPeerCheck(
        joined=lambda: False, joinable=lambda: False
    )

    controller.publish_device(devices[1])

    assert (sent, hashes) == ([], [])


def test_loaded_device_is_sent_without_hashing_it_again(
    controller, devices, gui, sent, hashes
):
    controller.peer_check = MirrorPeerCheck(joined=lambda: True)
    sha256 = file_sha256(devices[1])

    controller.publish_device(devices[1], sha256=sha256)

    assert hashes == []
    assert [message["sha256"] for message in sent] == [sha256]


def test_request_answered_when_nobody_seemed_to_mirror(controller, gui, sent):
    controller.peer_check = MirrorPeerCheck(
        joined=lambda: False, joinable=lambda: False
    )

    controller.answer_request(json.dumps({"origin": str(uuid.uuid4())}))
    gui.run_all()

    assert len(sent) == 1
