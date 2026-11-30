# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Mirror the protocol between protocol trees sharing one Redis — a laptop
joined to a portable DropBot and the Pi's own GUI.

Every settled local edit (steps, groups, order, cell values, columns) is
sent, after a ``PROTOCOL_MIRROR_DEBOUNCE_S`` quiet period, as the whole
protocol in the save format (PROTOCOL_TREE_MIRROR). A tree receiving one
turns its own tree into it with the undo machinery's
``apply_protocol_change`` — only what differs is written, rows keep their
objects and the selection — without sending it back, recording an undo
step, or marking the protocol modified when it was not. A tree already
showing that revision applies nothing.

A joined laptop asks for the Pi's protocol at start-up
(PROTOCOL_TREE_MIRROR_REQUEST) and asks before the answer replaces unsaved
edits; declining keeps the two apart for the session. The laptop shows the
Pi's protocol as its own unsaved-free copy, named after the Pi's.

The Pi applies a laptop's change only as far as its own GUI allows edits:
during a run, cell values with Advanced Mode on and no structural change;
anything else waits until the run ends. The laptop always follows the Pi.
"""

# Standard library imports.
import json
import time

# Third-party imports.
import dramatiq
from pydantic import ValidationError

# Enthought library imports.
from pyface.api import GUI
from pyface.qt.QtCore import QTimer
from traits.api import Bool, Callable, HasTraits, Instance, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import YES, confirm
from pluggable_protocol_tree.consts import (
    PROTOCOL_MIRROR_LISTENER_NAME,
    PROTOCOL_TREE_MIRROR,
    PROTOCOL_TREE_MIRROR_REQUEST,
    ProtocolTreeMirrorMessage,
    ProtocolTreeMirrorRequestMessage,
    protocol_tree_mirror_publisher,
    protocol_tree_mirror_request_publisher,
)
from pluggable_protocol_tree.models.protocol_mirror import (
    APPLY,
    SAME,
    SEND,
    ProtocolMirrorModel,
    protocol_revision,
)
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.protocol_history import (
    ProtocolHistory,
    apply_protocol_change,
    same_shape,
    snapshot_protocol,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    generate_class_method_dramatiq_listener_actor,
)
from microdrop_utils.remote_join import is_joined_remote

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _confirm_replace_unsaved():
    """Ask whether the portable's protocol may replace unsaved edits."""
    choice = confirm(
        None,
        "The portable's protocol is about to replace this one, which has "
        "unsaved changes.<br><br>Press <b>YES</b> to show the portable's "
        "protocol. Press <b>NO</b> to keep this one; the two then stay apart "
        "until MicroDrop is restarted.",
        title="Replace Unsaved Protocol?",
        cancel=False,
    )

    return choice == YES


class ProtocolMirrorController(HasTraits):
    """Send this tree's settled edits to the other trees and apply theirs."""

    #: The protocol mirrored.
    manager = Instance(RowManager)

    #: Debounce, echo and revision rules.
    model = Instance(ProtocolMirrorModel, ())

    #: Dirty state of the open protocol; None until a pane attaches, and
    #: nothing is sent or applied before then.
    protocol_state_tracker = Instance(PluggableProtocolStateTracker)

    #: Undo history, kept free of mirrored changes.
    protocol_history = Instance(ProtocolHistory)

    #: Returns (editable, structural): what this GUI lets its own user edit
    #: now. Gates a received change during a run.
    edit_policy = Callable()

    #: Asks the user before the answer to a request replaces unsaved edits;
    #: returns True to replace.
    confirm_replace = Callable(_confirm_replace_unsaved)

    #: Send a mirror / a request (payload dicts); overridable in tests.
    publish_mirror = Callable()
    publish_request = Callable()

    #: Runs a callable on the GUI thread (``GUI.invoke_later``).
    schedule = Callable(GUI.invoke_later)

    #: Monotonic clock source; overridable in tests.
    clock = Callable(time.monotonic)

    #: Listener actor for the mirror topics; None until declared.
    dramatiq_actor = Instance(dramatiq.Actor)

    #: Single-shot debounce timer, restarted on every change.
    _timer = Instance(QTimer)

    #: True while a received protocol is written into the tree.
    _applying = Bool(False)

    def _publish_mirror_default(self):
        return protocol_tree_mirror_publisher.publish

    def _publish_request_default(self):
        return protocol_tree_mirror_request_publisher.publish

    def declare_listener(self):
        """Create the listener actor; called once, at plugin start."""
        self.dramatiq_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=PROTOCOL_MIRROR_LISTENER_NAME,
            class_method=self._listener_routine,
        )

    def attach(self, protocol_state_tracker, protocol_history, edit_policy):
        """Bind the pane's collaborators; mirroring starts here."""
        self.trait_set(
            protocol_state_tracker=protocol_state_tracker,
            protocol_history=protocol_history,
            edit_policy=edit_policy,
        )

    # ---------------------------------------------------------- sending

    @observe("manager:cell_changed, manager:rows_changed", dispatch="ui")
    def _on_protocol_changed(self, event):
        if self._applying or self.protocol_state_tracker is None:
            return

        self.model.note_change(self.clock())
        self._arm_timer()

    def _arm_timer(self):
        if self._timer is None:
            self._timer = QTimer()
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self._on_timer_timeout)

        wait_s = self.model.seconds_until_due(self.clock())

        if wait_s is None:
            self._timer.stop()

            return

        self._timer.start(int(wait_s * 1000))

    def _on_timer_timeout(self):
        if self.model.claim_due(self.clock()):
            self.publish_protocol()

    def publish_protocol(self, answer_to=None):
        """Send the protocol to the other trees: after a settled edit when
        it changed, or always as the answer to ``answer_to``'s request."""
        snapshot = snapshot_protocol(self.manager)
        revision = protocol_revision(snapshot)

        if answer_to is None:
            verdict = self.model.publish_verdict(revision, self.clock())

            if verdict != SEND:
                logger.info(
                    f"Protocol mirror not sent ({verdict}): revision {revision[:8]}"
                )

                return

        self.model.shared_revision = revision
        tracker = self.protocol_state_tracker
        protocol_name = tracker.protocol_name if tracker is not None else ""

        logger.info(
            f"Protocol mirror sent: '{protocol_name}' revision {revision[:8]}, "
            f"origin {self.model.origin}"
            + (f", answering {answer_to}" if answer_to else "")
        )
        self.publish_mirror(
            {
                "origin": self.model.origin,
                "revision": revision,
                "protocol": json.dumps(self.manager.to_json()),
                "protocol_name": protocol_name,
                "answer_to": answer_to,
            }
        )

    def request_protocol(self):
        """Ask the other trees for their protocol when this process joined
        a portable's MicroDrop, so the laptop shows the Pi's protocol."""

        if not is_joined_remote():
            return

        self.model.start_awaiting(self.clock())
        logger.info(f"Protocol mirror request sent: origin {self.model.origin}")
        self.publish_request({"origin": self.model.origin})

    # -------------------------------------------------------- receiving

    def _listener_routine(self, message, topic):
        """Dramatiq worker thread: hand each mirror topic to its handler."""

        if topic == PROTOCOL_TREE_MIRROR:
            self.receive_protocol(message)

        elif topic == PROTOCOL_TREE_MIRROR_REQUEST:
            self.answer_request(message)

    def receive_protocol(self, message):
        """Queue another tree's protocol for the GUI thread."""

        try:
            mirror = ProtocolTreeMirrorMessage.model_validate_json(message)

        except ValidationError as exc:
            logger.warning(f"Protocol mirror: bad message dropped: {exc}")

            return

        if mirror.origin == self.model.origin:
            logger.debug("Protocol mirror: own message ignored")

            return

        logger.info(
            f"Protocol mirror received: '{mirror.protocol_name}' revision "
            f"{mirror.revision[:8]}, origin {mirror.origin}"
        )
        self.schedule(self.apply_mirror, mirror)

    def answer_request(self, message):
        """Send this tree's protocol to the tree that asked for it. A joined
        laptop never answers: the portable's protocol is the one to show."""

        try:
            request = ProtocolTreeMirrorRequestMessage.model_validate_json(message)

        except ValidationError as exc:
            logger.warning(f"Protocol mirror: bad request dropped: {exc}")

            return

        if request.origin == self.model.origin or is_joined_remote():
            return

        logger.info(f"Protocol mirror request answered: asked by {request.origin}")
        self.schedule(self.publish_protocol, request.origin)

    def apply_mirror(self, mirror):
        """Show ``mirror``'s protocol here (GUI thread), unless this tree
        already shows it, must not take it now, or the user keeps their own."""
        tracker = self.protocol_state_tracker

        if tracker is None:
            logger.info("Protocol mirror skipped: the protocol pane is not up yet")

            return

        snapshot = snapshot_protocol(self.manager)
        local_revision = protocol_revision(snapshot)
        verdict = self.model.receive_verdict(mirror, local_revision)
        answering = self.model.is_awaiting_answer(self.clock())

        if verdict != APPLY:
            if verdict == SAME:
                self.model.shared_revision = local_revision
                self.model.stop_awaiting()

            logger.info(
                f"Protocol mirror skipped ({verdict}): revision {mirror.revision[:8]}"
            )

            return

        if answering:
            self.model.stop_awaiting()

            if tracker.is_modified and not self.confirm_replace():
                self.model.detached = True
                logger.warning(
                    "Protocol mirror declined: this protocol's unsaved changes "
                    "are kept and it no longer follows the portable's"
                )

                return

        source = json.loads(snapshot)
        target = json.loads(mirror.protocol)

        if not is_joined_remote() and not self._allowed_now(source, target):
            self.model.deferred = mirror
            logger.info(
                f"Protocol mirror deferred: revision {mirror.revision[:8]} waits "
                "for the run to end"
            )

            return

        self._apply(mirror, source, target)

    def _allowed_now(self, source, target):
        if self.edit_policy is None:
            return True

        editable, structural = self.edit_policy()

        return self.model.apply_allowed(
            editable, structural, same_shape(source, target)
        )

    def _apply(self, mirror, source, target):
        """Write ``target`` into the tree with nothing sent back, no undo
        entry, and the modified flag as it was."""
        tracker = self.protocol_state_tracker
        was_modified = tracker.is_modified
        self._applying = True

        try:
            if self.protocol_history is None:
                apply_protocol_change(self.manager, source, target)

            else:
                with self.protocol_history.external_change():
                    apply_protocol_change(self.manager, source, target)

        finally:
            self._applying = False

        if is_joined_remote():
            # The laptop shows the portable's protocol: named after it, with
            # no file of its own for Save or AutoSave to overwrite.
            tracker.reset()
            tracker.protocol_name = mirror.protocol_name or tracker.protocol_name
            tracker.reseed_baseline(self.manager)

        elif not was_modified:
            tracker.reseed_baseline(self.manager)

        self.model.shared_revision = protocol_revision(snapshot_protocol(self.manager))

        logger.info(
            f"Protocol mirror applied: '{mirror.protocol_name}' revision "
            f"{mirror.revision[:8]} from {mirror.origin}, not sent back"
        )

    @observe("protocol_state_tracker:is_active", dispatch="ui")
    def _on_run_state_changed(self, event):
        """Apply the change a run held back once it ends."""
        mirror = self.model.deferred

        if event.new or mirror is None:
            return

        self.model.deferred = None
        logger.info(f"Protocol mirror: run ended, applying {mirror.revision[:8]}")

        # After the run's own end-of-run handlers have settled.
        self.schedule(self.apply_mirror, mirror)
