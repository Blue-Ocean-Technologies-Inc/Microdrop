# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Share the camera alignment between a portable and a joined laptop.

The portable (a frontend that joined no other) sends its live alignment as
DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR — the corners in its camera's pixels,
that frame's size and where they land on the device — after each change
and whenever a joined laptop asks. The joined laptop puts the latest one on
its "Portable camera" feed only, rescaled to the stream's frame, the way a
restore places an alignment: no undo entry, never sent back. Its own
cameras keep their alignments.

The laptop's own edits to the portable feed stay local until its user
confirms Apply to Portable, which sends them as
DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH. The portable applies a push as a local
edit (so it persists the portable's way) and answers with its new alignment
once, which the laptop then finds already in place.
"""

# Standard library imports.
from contextlib import contextmanager

# Enthought library imports.
from pyface.api import GUI
from pyface.qt.QtCore import QTimer
from traits.api import Bool, HasTraits, Instance, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import YES, confirm, warning
from notifications.consts import SEVERITY_SUCCESS, SEVERITY_WARNING

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import portable_camera_label
from microdrop_utils.remote_join import is_joined_remote, joined_host_name

# Local imports.
from ..consts import (
    APPLY_ALIGNMENT_TO_PORTABLE_QUESTION,
    APPLY_ALIGNMENT_TO_PORTABLE_TITLE,
    CAMERA_ALIGNMENT_CATEGORY_ID,
    CAMERA_ALIGNMENT_MIRROR_DEBOUNCE_MS,
    PKG,
    PUSH_ACCEPTED_TITLE_TEMPLATE,
    PUSH_REFUSED_TITLE_TEMPLATE,
    CameraAlignmentMirrorMessage,
    CameraAlignmentMirrorRequestMessage,
    CameraAlignmentPushResultMessage,
    camera_alignment_mirror_publisher,
    camera_alignment_mirror_request_publisher,
    camera_alignment_push_publisher,
    camera_alignment_push_result_publisher,
)
from ..utils.alignment_geometry import camera_quad_in_frame, quads_close
from .camera_alignment_controller import CameraAlignmentWorkflowController

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def is_portable_camera(camera):
    """Whether ``camera`` (a CameraIdentity) is the joined portable's camera
    feed, whose alignment is the portable's and kept in memory only."""
    return is_joined_remote() and camera.label == portable_camera_label(
        joined_host_name()
    )


def quad_in_frame_if_possible(camera_quad, frame_size, target_size):
    """Return ``(quad, size)``: ``camera_quad`` (pixels of a ``frame_size``
    frame) in pixels of a ``target_size`` frame, or unchanged when no
    scaling places it there (no target, another picture shape)."""
    scaled = (
        camera_quad_in_frame(camera_quad, frame_size, target_size)
        if target_size is not None
        else None
    )

    if scaled is None:
        return [list(point) for point in camera_quad], list(frame_size)

    return scaled, list(target_size)


def alignment_matches(mirror, live):
    """Whether ``mirror`` (a CameraAlignmentMirrorMessage) is the ``live``
    alignment ``(camera quad, frame size, scene quad)``, once its corners
    are rescaled to the live frame."""

    if live is None:
        return False

    live_quad, live_frame_size, live_scene_quad = live
    camera_quad = camera_quad_in_frame(
        mirror.camera_quad, mirror.frame_size, live_frame_size
    )

    return (
        camera_quad is not None
        and quads_close(camera_quad, live_quad)
        and quads_close(mirror.scene_quad, live_scene_quad)
    )


class CameraAlignmentMirrorController(HasTraits):
    """Send a portable's camera alignment to a joined laptop, put it on the
    laptop's portable feed, and send the laptop's back on its user's
    word."""

    #: Owns the live alignment and converts it to and from camera pixels.
    alignment = Instance(CameraAlignmentWorkflowController)

    #: True on a joined laptop while the portable's camera feed runs: the
    #: portable's alignment is shown, and Apply to Portable is offered.
    portable_feed_active = Bool(False)

    #: The portable's latest alignment (laptop), kept until the feed can
    #: place it.
    _portable_alignment = Instance(CameraAlignmentMirrorMessage)

    #: True while a received alignment is put on the live one: that change
    #: is not this viewer's own, so it is not sent.
    _applying = Bool(False)

    #: Holds the portable's send until its alignment stops changing.
    _publish_timer = Instance(QTimer)

    # ----------------------------------------------------- shared helpers

    def _origin(self):
        return str(self.alignment.model.uuid)

    @contextmanager
    def _applying_received(self):
        self._applying = True

        try:
            yield

        finally:
            self._applying = False

    def _message_for(self, camera_quad, frame_size, scene_quad):
        return {
            "origin": self._origin(),
            "device_key": self.alignment.model.device_key,
            "frame_size": list(frame_size),
            "camera_quad": [list(point) for point in camera_quad],
            "scene_quad": [list(point) for point in scene_quad],
        }

    @observe("alignment:model:camera_perspective:transformation")
    def _on_alignment_changed(self, event):
        """A portable sends its own changes; a joined laptop puts the
        portable's alignment back over a restore on the portable feed."""

        if self._applying:
            return

        if not is_joined_remote():
            self._schedule_publish()

            return

        if (
            self.portable_feed_active
            and self.alignment.model.camera_perspective.restoring
        ):
            # Mid-restore: the rects are set one after the other.
            GUI.invoke_later(self.apply_portable_alignment)

    # ------------------------------------------- portable (joined no other)

    def _schedule_publish(self):

        if self._publish_timer is None:
            self._publish_timer = QTimer()
            self._publish_timer.setSingleShot(True)
            self._publish_timer.setInterval(CAMERA_ALIGNMENT_MIRROR_DEBOUNCE_MS)
            self._publish_timer.timeout.connect(self.publish_alignment)

        self._publish_timer.start()

    def publish_alignment(self):
        """Send this portable's live alignment to a joined laptop; nothing
        while it is incomplete or the camera shows no picture."""
        live = self.alignment.live_camera_alignment()

        if live is None:
            logger.debug("Camera alignment mirror not sent: no complete alignment")

            return

        camera_quad, frame_size, scene_quad = live
        message = self._message_for(camera_quad, frame_size, scene_quad)

        logger.info(
            f"Camera alignment mirror sent: {message['device_key']}, frame "
            f"{frame_size[0]:g}x{frame_size[1]:g}, origin {message['origin']}"
        )
        camera_alignment_mirror_publisher.publish(message)

    def answer_request(self, message):
        """Send this portable's alignment to the laptop that asked. Called
        on the Dramatiq worker thread."""
        request = CameraAlignmentMirrorRequestMessage.model_validate_json(message)

        if request.origin == self._origin() or is_joined_remote():
            return

        logger.info(
            f"Camera alignment mirror request answered: asked by {request.origin}"
        )
        GUI.invoke_later(self.publish_alignment)

    def receive_push(self, message):
        """Take a joined laptop's confirmed alignment as this portable's.
        Called on the Dramatiq worker thread."""
        push = CameraAlignmentMirrorMessage.model_validate_json(message)

        if push.origin == self._origin() or is_joined_remote():
            return

        logger.info(
            f"Camera alignment push received: {push.device_key}, frame "
            f"{push.frame_size[0]:g}x{push.frame_size[1]:g}, origin {push.origin}"
        )
        GUI.invoke_later(self.apply_push, push)

    def apply_push(self, push):
        """Apply ``push`` as a local edit and tell the laptop whether it
        was; once applied, send the result back once (the changes it makes
        are not sent one by one)."""
        reason = self._push_refusal(push)

        if not reason:
            try:
                with self._applying_received():
                    self.alignment.place_camera_alignment(
                        push.camera_quad,
                        push.frame_size,
                        push.scene_quad,
                        as_restore=False,
                    )

            except ValueError as exc:
                reason = f"{exc} on the portable"

        self._answer_push(push, reason)

        if reason:
            logger.warning(f"Camera alignment push refused: {reason}")

            return

        logger.info(f"Camera alignment push applied on {push.device_key}")
        self.alignment.show_canvas_note(
            "Camera alignment replaced by the joined computer's"
        )

        self.publish_alignment()

    def _push_refusal(self, push):
        """Why ``push`` cannot replace this portable's alignment; "" when
        it can."""
        model = self.alignment.model

        if push.device_key != model.device_key:
            return (
                f"it was made on {push.device_key}, but {model.device_key} is "
                "loaded on the portable"
            )

        if not model.editable:
            return "a protocol is running on the portable"

        return ""

    def _answer_push(self, push, reason):
        result = {"origin": push.origin, "accepted": not reason, "reason": reason}

        logger.info(
            f"Camera alignment push result sent to {push.origin}: "
            f"{'applied' if not reason else 'refused'}"
        )
        camera_alignment_push_result_publisher.publish(result)

    # ------------------------------------------------------- joined laptop

    @observe("alignment:camera_model:[camera_identity,provider_feed_active]")
    def _follow_portable_feed(self, event):
        """Ask for the portable's alignment whenever its feed starts."""
        camera_model = self.alignment.camera_model
        active = (
            camera_model is not None
            and camera_model.provider_feed_active
            and is_portable_camera(camera_model.camera_identity)
        )

        if active == self.portable_feed_active:
            return

        self.portable_feed_active = active

        if active:
            self.request_alignment()
            self.apply_portable_alignment()

    def request_alignment(self):
        logger.info(f"Camera alignment mirror request sent: origin {self._origin()}")
        camera_alignment_mirror_request_publisher.publish({"origin": self._origin()})

    def receive_alignment(self, message):
        """Keep the portable's alignment and show it on the portable feed.
        Called on the Dramatiq worker thread."""
        mirror = CameraAlignmentMirrorMessage.model_validate_json(message)

        if mirror.origin == self._origin() or not is_joined_remote():
            return

        logger.info(
            f"Camera alignment mirror received: {mirror.device_key}, frame "
            f"{mirror.frame_size[0]:g}x{mirror.frame_size[1]:g}, origin {mirror.origin}"
        )
        GUI.invoke_later(self._keep_and_apply, mirror)

    def _keep_and_apply(self, mirror):
        self._portable_alignment = mirror
        self.apply_portable_alignment()

    @observe("alignment:live_frame_size")
    def _place_on_new_frame(self, event):
        self.apply_portable_alignment()

    def device_loaded(self):
        """The view of a newly loaded device is built: a portable alignment
        held for that device can be placed now."""
        self.apply_portable_alignment()

    def apply_portable_alignment(self):
        """Put the portable's latest alignment on the portable feed as a
        restore — held while another device is loaded or the feed shows no
        picture, skipped when already in place."""
        mirror = self._portable_alignment

        if mirror is None or not self.portable_feed_active:
            return

        device_key = self.alignment.model.device_key

        if mirror.device_key != device_key:
            logger.info(
                f"Camera alignment mirror held: made on {mirror.device_key}, "
                f"{device_key} is loaded here"
            )

            return

        if alignment_matches(mirror, self.alignment.live_camera_alignment()):
            logger.debug("Camera alignment mirror already in place")

            return

        try:
            with self._applying_received():
                self.alignment.place_camera_alignment(
                    mirror.camera_quad,
                    mirror.frame_size,
                    mirror.scene_quad,
                    as_restore=True,
                )

        except ValueError as exc:
            logger.info(f"Camera alignment mirror held: {exc}")

            return

        logger.info(
            f"Camera alignment mirror applied to the portable camera feed on "
            f"{device_key}, not sent back"
        )

    def receive_push_result(self, message):
        """Show the portable's answer to this laptop's push. Called on the
        Dramatiq worker thread."""
        result = CameraAlignmentPushResultMessage.model_validate_json(message)

        if result.origin != self._origin():
            return

        logger.info(
            f"Camera alignment push result received: "
            f"{'applied' if result.accepted else f'refused, {result.reason}'}"
        )
        GUI.invoke_later(self._show_push_result, result)

    def _show_push_result(self, result):
        """Say whether the portable took this laptop's alignment, as a
        notification (no dialog)."""
        name = joined_host_name() or "the portable"

        if result.accepted:
            title = PUSH_ACCEPTED_TITLE_TEMPLATE.format(name=name)
            detail, severity = "", SEVERITY_SUCCESS

        else:
            title = PUSH_REFUSED_TITLE_TEMPLATE.format(name=name)
            detail, severity = f"Not applied: {result.reason}.", SEVERITY_WARNING

        self.alignment.post_notification(
            {
                "title": title,
                "detail": detail,
                "severity": severity,
                "category": "camera",
                "category_id": CAMERA_ALIGNMENT_CATEGORY_ID,
                "source": PKG,
                "thread_id": f"{CAMERA_ALIGNMENT_CATEGORY_ID}.push_to_portable",
            }
        )

    def apply_to_portable(self):
        """Send the alignment shown on the portable feed to the portable,
        once the user confirms that it replaces the portable's."""
        model = self.alignment.model
        parent = self.alignment.get_dialog_parent()

        if not self.portable_feed_active:
            return

        if not model.editable:
            warning(
                parent,
                "A protocol is running — the portable's alignment cannot change "
                "until it stops.",
                title=APPLY_ALIGNMENT_TO_PORTABLE_TITLE,
            )

            return

        live = self.alignment.live_camera_alignment()

        if live is None:
            warning(
                parent,
                "There is no complete camera alignment to send — align the "
                "portable camera's feed first.",
                title=APPLY_ALIGNMENT_TO_PORTABLE_TITLE,
            )

            return

        answer = confirm(
            parent,
            APPLY_ALIGNMENT_TO_PORTABLE_QUESTION,
            title=APPLY_ALIGNMENT_TO_PORTABLE_TITLE,
            detail=(
                f"The alignment shown here for {joined_host_name()}'s camera "
                f"becomes its own, saved on {joined_host_name()}."
            ),
        )

        if answer != YES:
            logger.info("Camera alignment push cancelled")

            return

        camera_quad, frame_size, scene_quad = live

        # Back to the portable's own frame when its size is known; the
        # portable rescales whatever it gets to its live frame anyway.
        source_size = (
            self._portable_alignment.frame_size
            if self._portable_alignment is not None
            else None
        )
        camera_quad, frame_size = quad_in_frame_if_possible(
            camera_quad, frame_size, source_size
        )
        message = self._message_for(camera_quad, frame_size, scene_quad)

        logger.info(
            f"Camera alignment push sent: {message['device_key']}, frame "
            f"{frame_size[0]:g}x{frame_size[1]:g}, origin {message['origin']}"
        )
        camera_alignment_push_publisher.publish(message)
