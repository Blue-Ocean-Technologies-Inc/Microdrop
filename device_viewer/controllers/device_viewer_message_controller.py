# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Dramatiq listener for the Device Viewer: routes each subscribed topic to an
``_on_<topic>_triggered`` handler acting on the dock pane.

Handlers run on the Dramatiq worker thread. Direct widget calls are marshalled
to the GUI thread (``GUI.invoke_later`` or a Qt signal); model trait writes are
not, so the pane's observers on those traits still fire on the worker thread
(#754). The pane's model is loaded from launch, so every handler works before
the pane's view is built (#1087); camera requests that arrive before the
camera panel is built build the pane and wait for the panel (see
``deliver_to_camera_widget``).
"""

# Standard library imports.
import json
import os

# Third-party imports.
import dramatiq

# Enthought library imports.
from pyface.api import GUI
from pyface.tasks.api import TraitsDockPane
from traits.api import HasTraits, Instance, Str, provides

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import error
from notifications.consts import (
    LOG_RECORDED_EXTRA,
    SEVERITY_ERROR,
    notification_publisher,
)
from pluggable_protocol_tree.models.display_state import ProtocolTreeDisplayMessage
from remote_join_status.consts import RemoteJoinResyncRequestMessage

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    basic_listener_actor_routine,
    generate_class_method_dramatiq_listener_actor,
)
from microdrop_utils.i_dramatiq_controller_base import IDramatiqControllerBase
from microdrop_utils.listener_queue import is_other_process
from microdrop_utils.remote_join import is_joined_remote, joined_host_name

# Local imports.
from ..consts import (
    PKG,
    ElectrodesMirrorMessage,
    ElectrodesMirrorRequestMessage,
    PKG_name,
    camera_controls_applied_publisher,
    camera_settings_applied_publisher,
    camera_source_selected_publisher,
    listener_name,
)
from ..models.messages import DeviceViewerMessageModel
from ..utils.message_utils import gui_models_to_message_model
from .camera_requests import (
    answer_camera_unavailable,
    deliver_to_camera_widget,
    parse_camera_controls_request,
    parse_camera_select_source_request,
    parse_camera_settings_request,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


@provides(IDramatiqControllerBase)
class DeviceViewerMessageController(HasTraits):
    """Own the Device Viewer's Dramatiq listener and its topic handlers."""

    #: Device Viewer dock pane whose model and widgets the handlers drive.
    pane = Instance(TraitsDockPane)

    #: Label used by the dispatch routine's log lines.
    name = Str(f"{PKG_name} Message Controller")

    #: Dramatiq actor name the message router routes this pane's topics to.
    listener_name = listener_name

    #: Actor registered under ``listener_name``; dispatches to the handlers.
    dramatiq_listener_actor = Instance(dramatiq.Actor)

    def traits_init(self):
        logger.info("Starting DeviceViewer listener")

        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=self.listener_name, class_method=self.listener_actor_routine
        )

    def listener_actor_routine(self, message, topic):
        return basic_listener_actor_routine(self, message, topic)

    @staticmethod
    def _camera_display_only(request):
        """Return True, logging it, when this process joined a portable's
        MicroDrop: its camera panel only shows the portable's camera, and
        the portable's own panel answers ``request`` (captures, recordings
        and camera setups of a protocol run happen there, once)."""

        if not is_joined_remote():
            return False

        logger.debug(
            f"Camera {request} request left to {joined_host_name()}'s camera "
            "panel: this joined panel only displays"
        )

        return True

    # ------- Dramatiq handlers ---------------------------

    def _on_chip_inserted_triggered(self, message):
        if message.lower() == "true" and self.pane.model:
            self.pane.publish_controller.message_buffer = gui_models_to_message_model(
                self.pane.model
            ).serialize()

    def _on_realtime_mode_updated_triggered(self, message):
        if self.pane.model:
            self.pane.model.realtime_mode = message.lower() == "true"

    def _on_phase_navigation_mode_triggered(self, message):
        GUI.invoke_later(
            self.pane.apply_phase_navigation_mode, message.lower() == "true"
        )

    def _on_phase_navigation_request_triggered(self, message):
        # Nav requests drive the route-execution service (actuated_channels +
        # its QTimer), so marshal onto the GUI thread.
        GUI.invoke_later(self._apply_phase_navigation_request, message)

    def _apply_phase_navigation_request(self, message):
        service = self.pane.model.route_execution_service if self.pane.model else None

        if service is None:
            return

        try:
            request = json.loads(message)
        except (ValueError, TypeError) as e:
            logger.warning(f"Bad phase-navigation request {message!r}: {e}")
            return

        if not isinstance(request, dict):
            logger.warning(f"Bad phase-navigation request {message!r}: not an object")
            return

        action = request.get("action")

        if action == "prev":
            service.goto_prev_phase()
        elif action == "next":
            service.goto_next_phase()
        elif action == "goto":
            try:
                index = int(request.get("index", 0))
            except (ValueError, TypeError) as e:
                logger.warning(f"Bad phase-navigation index in {message!r}: {e}")
                return

            service.goto_phase(index)
        else:
            logger.warning(f"Unknown phase-navigation action: {action!r}")

    def _on_load_svg_request_triggered(self, message):
        """Load the SVG at ``message`` (a file path) into the device view.

        Lets another plugin switch devices over pub/sub instead of reaching
        into this pane. Rebuilding the electrode scene touches Qt, so the work
        is marshalled to the GUI thread. ``_set_device_view_from_svg`` handles
        and reports its own exceptions, so there is nothing left to catch here.
        """
        svg_path = str(message or "").strip()

        if not svg_path or not os.path.isfile(svg_path):
            logger.warning(f"load-svg request for missing file: {svg_path!r}")
            return

        GUI.invoke_later(self.pane._set_device_view_from_svg, svg_path)

    def _on_disconnected_triggered(self, message):
        logger.debug("Disconnected from dropbot")

        self.pane.model.realtime_mode = False
        self.pane.model.connected = False

        # Re-enable the view in case a halt disabled it.
        GUI.invoke_later(self.pane.device_view.setInteractive, True)

    def _on_connected_triggered(self, message):
        logger.debug("Connected from dropbot")
        self.pane.model.connected = True

    def _on_disabled_channels_changed_triggered(self, message):
        """Mirror the channels the hardware reports as disabled (after a halt
        or an actuation discrepancy) onto the electrodes model's hardware
        set; the user's own disables are left alone."""
        if self.pane.device_viewer_advanced_preferences.allow_hardware_disables:
            data = json.loads(message)
            disabled_set = set(data.get("channels", []))

            logger.info(
                f"DEVICE VIEWER: Received disabled channels change: "
                f"{len(disabled_set)} channels disabled"
            )
            self.pane.model.electrodes.hardware_disabled_channels = disabled_set
        else:
            logger.warning(
                f"Hardware disabled channels ({message}) not applied to view. "
                f"Change behaviour in preferences/advanced settings."
            )

    def _on_halted_triggered(self, message_str):
        data = json.loads(message_str)
        name = data.get("name", "")

        if name == "output-current-exceeded":
            logger.error(
                "Output current exceeded Device viewer blocked till reconnection.",
                extra=LOG_RECORDED_EXTRA,
            )
            GUI.invoke_later(
                lambda: error(
                    None,
                    title="DropBot Halted",
                    message="<b>Device viewer</b>: Dropbot halt due to output current "
                    "exceeded event. Channels disabled, and re-enabling them is "
                    "blocked till reconnection.",
                )
            )
            GUI.invoke_later(self.pane.device_view.setInteractive, False)

    def _on_display_state_triggered(self, message_model_serial):
        # Emitted as a Qt signal: the slot touches QGraphicsObjects, which
        # must not run on the Dramatiq worker thread.
        self.pane.device_view.display_state_signal.emit(message_model_serial)

    def _on_protocol_tree_display_state_triggered(self, message_serial):
        """Adapt a ProtocolTreeDisplayMessage into a DeviceViewerMessageModel,
        so the tree reuses the legacy grid's display_state_signal pipeline."""
        msg = ProtocolTreeDisplayMessage.deserialize(message_serial)
        id_to_channel = self.pane.model.electrodes.electrode_ids_channels_map

        channels_activated = {
            id_to_channel[eid]
            for eid in msg.electrodes
            if id_to_channel.get(eid) is not None
        }

        rich = DeviceViewerMessageModel(
            channels_activated=channels_activated,
            routes=[
                (route, self.pane.model.routes.get_available_color())
                for route in msg.routes
            ],
            step_info={
                "step_id": msg.step_id,
                "step_label": msg.step_label,
                "free_mode": msg.free_mode,
            },
            editable=msg.editable,
            execution_params=msg.execution_params,
        )

        self.pane.device_view.display_state_signal.emit(rich.serialize())

    def _on_protocol_running_triggered(self, message):
        logger.debug(f"Protocol running is {message}")

        running = message.lower() == "true"

        if self.pane.model:
            self.pane.model.protocol_running = running

        widget = self.pane.camera_control_widget

        # A run that ended without its restore request (a crash, a failed
        # pre-start) must not leave the camera leased.
        if not running and widget and widget.camera_model.camera_leased:
            logger.info("Protocol ended: camera lease released")
            widget.camera_model.camera_leased = False

    def _on_advanced_mode_change_triggered(self, message):
        """Operator toggled Advanced Mode. While a protocol is running, this
        is what keeps the viewer editable: Advanced on -> editable (the user
        can actuate electrodes, reflected to hardware); off -> locked back to
        display. Idle editability is selection/mode-driven, so only act during
        a run (#434)."""
        advanced = message.lower() == "true"

        if self.pane.model and self.pane.model.protocol_running:
            self.pane.model.editable = advanced

    def _on_capacitance_updated_triggered(self, message):
        """Store the DropBot's latest capacitance reading on the model."""
        capacitance_str = json.loads(message).get("capacitance", None)

        if capacitance_str is not None:
            capacitance = float(capacitance_str.split("pF")[0])
            self.pane.model.last_capacitance = capacitance

    def _on_screen_capture_triggered(self, message):
        """Forward a screen-capture request (optional JSON options) to the
        camera widget."""
        logger.debug(f"Screen capture triggered: {message}")

        if not self.pane.model or self._camera_display_only("screen capture"):
            return

        capture_data = None

        if message and message.strip():
            try:
                capture_data = json.loads(message)
            except (json.JSONDecodeError, TypeError):
                logger.debug(
                    "Screen capture message is not JSON, using default capture"
                )

        deliver_to_camera_widget(
            self.pane, lambda widget: widget.screen_capture_signal.emit(capture_data)
        )

    def _on_set_controls_triggered(self, message):
        """Another plugin's CameraControlsRequest (exposure/focus); applied on
        the GUI thread by the camera widget, which answers the applied
        signal itself. An invalid request, or one whose camera panel failed
        to build, is answered ok=False here instead, so a waiting requester
        fails fast rather than timing out."""

        if self._camera_display_only("set controls"):
            return

        request, reply = parse_camera_controls_request(message)

        if reply is not None:
            camera_controls_applied_publisher.publish(reply)

            return

        deliver_to_camera_widget(
            self.pane,
            lambda widget: widget.camera_controls_signal.emit(request),
            answer_camera_unavailable(
                camera_controls_applied_publisher,
                {"request_id": request["request_id"]},
            ),
        )

    def _on_apply_settings_triggered(self, message):
        """Another plugin's CameraSettingsRequest (a protocol step's capture
        setup); applied on the GUI thread by the camera widget, which
        answers the applied signal itself. An invalid request, or one whose
        camera panel failed to build, is answered ok=False here instead."""

        if self._camera_display_only("apply settings"):
            return

        request, reply = parse_camera_settings_request(message)

        if reply is not None:
            camera_settings_applied_publisher.publish(reply)

            return

        deliver_to_camera_widget(
            self.pane,
            lambda widget: widget.camera_settings_signal.emit(request),
            answer_camera_unavailable(
                camera_settings_applied_publisher,
                {"request_id": request["request_id"]},
            ),
        )

    def _on_screen_recording_triggered(self, message):
        """Forward a JSON screen-recording command to the camera widget."""
        logger.info(f"Screen recording triggered: {message}")

        if not (self.pane.model and message and message.strip()):
            return

        if self._camera_display_only("screen recording"):
            return

        try:
            recording_data = json.loads(message)
        except (json.JSONDecodeError, TypeError):
            logger.warning(
                f"Screen recording message is not valid JSON, ignoring: {message!r}"
            )

            return

        deliver_to_camera_widget(
            self.pane,
            lambda widget: widget.screen_recording_signal.emit(recording_data),
        )

    def _on_camera_active_triggered(self, message):
        """Forward a camera on/off request to the camera widget. While a
        protocol run leases the camera (see _on_select_source_triggered),
        "false" is ignored and "true" still applies."""
        logger.debug(f"Camera activation triggered: {message}")

        if not self.pane.model or self._camera_display_only("camera on/off"):
            return

        active = message.lower() == "true"

        def deliver(widget):

            if not active and widget.camera_model.camera_leased:
                logger.info("Camera kept on: leased by a protocol run")

                return

            widget.camera_active_signal.emit(active)

        deliver_to_camera_widget(self.pane, deliver)

    def _on_select_source_triggered(self, message):
        """Another plugin's CameraSelectSourceRequest; applied on the GUI
        thread by the camera widget, whose controller answers
        DEVICE_VIEWER_CAMERA_SOURCE_SELECTED and then publishes the camera
        state. An invalid request, or one arriving with no camera widget,
        is answered ok=False here, so a waiting requester fails fast; so is
        one whose camera panel failed to build.

        Every valid request sets the camera lease: active=True takes it (the
        run holds the camera on against camera_active "false"), anything
        else releases it — so the run-end restore releases it whatever it
        carries. Set on receipt rather than on the GUI thread, so a
        camera_active "false" handled after this request cannot slip in
        before the selection is applied; a request waiting for the camera
        panel sets it on delivery, ahead of the requests queued behind it."""

        if self._camera_display_only("select source"):
            return

        request, reply = parse_camera_select_source_request(message)

        if reply is not None:
            widget = self.pane.camera_control_widget
            reply["active"] = bool(widget and widget.camera_model.camera_active)
            camera_source_selected_publisher.publish(reply)

            return

        def deliver(widget):
            widget.camera_model.camera_leased = request["active"] is True
            widget.camera_select_source_signal.emit(request)

        deliver_to_camera_widget(
            self.pane,
            deliver,
            answer_camera_unavailable(
                camera_source_selected_publisher,
                {
                    "request_id": request["request_id"],
                    "label": request["label"],
                    "active": False,
                },
            ),
        )

    def _on_electrodes_mirror_triggered(self, message):
        """Show another frontend's actuated channels on this view."""
        mirror = ElectrodesMirrorMessage.model_validate_json(message)

        if mirror.origin == str(self.pane.model.uuid):
            return

        logger.debug(
            f"Electrodes mirror received: origin {mirror.origin}, "
            f"{len(mirror.channels)} channels"
        )
        GUI.invoke_later(self._apply_mirrored_channels, set(mirror.channels))

    def _apply_mirrored_channels(self, channels):
        # Not republished to the hardware, the protocol or the other views,
        # and not recorded for undo.
        with self.pane.publish_controller.suppressed_publishing():
            self.pane.model.electrodes.actuated_channels = channels

    def _on_electrodes_mirror_request_triggered(self, message):
        """Answer another frontend's device viewer with this one's channels."""
        request = ElectrodesMirrorRequestMessage.model_validate_json(message)

        if request.origin == str(self.pane.model.uuid):
            return

        logger.info(f"Electrodes mirror request answered: asked by {request.origin}")
        self.pane.publish_controller.peer_check.note_peer()
        GUI.invoke_later(self.pane.publish_controller.publish_electrodes_snapshot)

    def _on_device_mirror_triggered(self, message):
        """Load the device another frontend's user loaded."""
        self.pane.device_mirror.receive_device(message)

    def _on_device_mirror_request_triggered(self, message):
        """Answer another frontend's device viewer with this one's device."""
        self.pane.device_mirror.answer_request(message)

    def _on_layout_mirror_triggered(self, message):
        """Show another frontend's routes, zones or disabled channels."""
        self.pane.layout_mirror.receive_layout(message)

    def _on_layout_mirror_request_triggered(self, message):
        """Answer a joined laptop with this portable's layout."""
        self.pane.layout_mirror.answer_request(message)

    def _on_camera_alignment_mirror_triggered(self, message):
        """Show the portable's camera alignment on its feed (joined laptop)."""
        self.pane.camera_alignment_mirror.receive_alignment(message)

    def _on_camera_alignment_mirror_request_triggered(self, message):
        """Answer a joined laptop with this portable's camera alignment."""
        self.pane.camera_alignment_mirror.answer_request(message)

    def _on_resync_request_triggered(self, message):
        """Ask the portable again for all this view mirrors, once this joined
        laptop's link to it is back."""
        request = RemoteJoinResyncRequestMessage.model_validate_json(message)

        if is_other_process(request.origin):
            return

        GUI.invoke_later(self._resync_mirrors)

    def _resync_mirrors(self):
        pane = self.pane

        logger.info("Device viewer mirrors asking the portable again")

        pane.device_mirror.request_device()
        pane.publish_controller.request_electrodes_mirror(event=None)

        # Asked for anyway once a device the portable sends loads; this one
        # covers a device that did not change.
        if pane.device_mirror.device_sha256:
            pane.layout_mirror.request_layout()

        if pane.camera_alignment_mirror.portable_feed_active:
            pane.camera_alignment_mirror.request_alignment()

    def _on_camera_alignment_push_triggered(self, message):
        """Take a joined laptop's confirmed camera alignment as this one."""
        self.pane.camera_alignment_mirror.receive_push(message)

    def _on_camera_alignment_push_result_triggered(self, message):
        """Show the portable's answer to this laptop's camera alignment."""
        self.pane.camera_alignment_mirror.receive_push_result(message)

    def _on_drops_detected_triggered(self, message):
        """Switch on the electrodes where liquid was found. A failed detection
        changes nothing, and is reported when this view started it."""
        reply = json.loads(message)
        model = self.pane.model
        started_here = model.find_liquid_pending
        model.find_liquid_pending = False

        if not reply.get("success", True):
            reason = reply.get("error") or "The device gave no reason."
            logger.info(f"Droplet detection failed: {reason}")

            if started_here:
                notification_publisher.publish(
                    {
                        "title": "Find Liquid failed",
                        "detail": reason,
                        "severity": SEVERITY_ERROR,
                        "category": "hardware",
                        "source": PKG,
                    }
                )

            return

        model.electrodes.actuated_channels.update(reply.get("detected_channels") or [])
