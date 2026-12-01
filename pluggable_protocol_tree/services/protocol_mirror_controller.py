# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Mirror the protocol and its runs between a portable's GUI and the laptop
joined to it (both on the portable's Redis).

Exactly one side is in charge: the laptop while it holds the portable's
input lock (``InputLockWatch``), the portable otherwise.

- Protocol: every settled edit on the side in charge is sent, after a
  ``PROTOCOL_MIRROR_DEBOUNCE_S`` quiet period, as the whole protocol in the
  save format (PROTOCOL_TREE_MIRROR). The portable also sends what applying
  a laptop's protocol left, so both converge. A receiving tree turns its
  own tree into it with the undo machinery's ``apply_protocol_change``
  (only what differs is written, rows keep their objects and the
  selection), without sending it back, recording an undo step, or marking
  the protocol modified when it was not. A joined laptop asks for the
  portable's protocol once its pane is up (PROTOCOL_TREE_MIRROR_REQUEST).
- Runs: execution stays on the portable. The laptop in charge sends its
  run controls (PROTOCOL_TREE_RUN_REQUEST); the portable runs them as if
  pressed there and sends every executor event back
  (PROTOCOL_TREE_RUN_STATE), which the laptop replays into its own
  executor signals, so its status display follows the portable's run.
  Run first sends an edit still in its debounce and names the protocol's
  revision; the portable starts only once it shows that revision (waiting
  ``RUN_REQUEST_PROTOCOL_WAIT_S`` for a mirror still on its way), else
  refuses and tells the laptop (PROTOCOL_TREE_RUN_REFUSED).

Nothing is snapshotted or sent while nobody is joined, and the input lock
is watched only on a joined laptop or a portable that can be joined.

The portable takes protocols and run requests only from the computer that
holds its input lock, and applies a protocol only as far as its own GUI
allows edits: during a run, cell values with Advanced Mode on and no
structural change; anything else waits until the run ends.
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
from traits.api import (
    Bool,
    Callable,
    Event,
    HasTraits,
    Instance,
    Property,
    Str,
    observe,
)

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    MIRRORED_EXECUTOR_EVENTS,
    PROTOCOL_MIRROR_LISTENER_NAME,
    PROTOCOL_TREE_MIRROR,
    PROTOCOL_TREE_MIRROR_REQUEST,
    PROTOCOL_TREE_RUN_REFUSED,
    PROTOCOL_TREE_RUN_REQUEST,
    PROTOCOL_TREE_RUN_STATE,
    RUN_ACTION_START,
    RUN_REFUSED_DIFFERENT_PROTOCOL,
    RUN_REQUEST_PROTOCOL_CHECK_MS,
    RUN_REQUEST_PROTOCOL_WAIT_S,
    ProtocolTreeMirrorMessage,
    ProtocolTreeMirrorRequestMessage,
    ProtocolTreeRunRefusedMessage,
    ProtocolTreeRunRequestMessage,
    ProtocolTreeRunStateMessage,
    protocol_tree_mirror_publisher,
    protocol_tree_mirror_request_publisher,
    protocol_tree_run_refused_publisher,
    protocol_tree_run_request_publisher,
    protocol_tree_run_state_publisher,
)
from pluggable_protocol_tree.execution.executor import ProtocolExecutor
from pluggable_protocol_tree.models.protocol_mirror import (
    APPLY,
    SAME,
    SEND,
    ProtocolMirrorModel,
    decode_event_value,
    encode_event_value,
    protocol_revision,
)
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.input_lock_watch import InputLockWatch
from pluggable_protocol_tree.services.protocol_history import (
    ProtocolHistory,
    apply_protocol_change,
    same_shape,
    snapshot_protocol,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)
from remote_join_status.consts import (
    REMOTE_JOIN_RESYNC_REQUEST,
    RemoteJoinResyncRequestMessage,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    generate_class_method_dramatiq_listener_actor,
)
from microdrop_utils.listener_queue import is_other_process
from microdrop_utils.remote_join import is_joined_remote
from microdrop_utils.remote_join_keys import this_host_name
from microdrop_utils.system_config import is_rpi

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Executor events logged at info level; the per-step and per-phase ones
#: are logged at debug, as they come many times a run.
_RUN_LIFECYCLE_EVENTS = frozenset(
    {
        "protocol_started",
        "protocol_paused",
        "protocol_resumed",
        "protocol_finished",
        "protocol_aborted",
        "protocol_error",
    }
)

#: Events that carry the run's scope to the laptop.
_RUN_SCOPE_EVENTS = frozenset({"protocol_started", "protocol_wait_started"})


class ProtocolMirrorController(HasTraits):
    """Keep the protocol and its runs the same on both sides of a join."""

    #: The protocol mirrored.
    manager = Instance(RowManager)

    #: This GUI's executor: the portable's runs, the laptop's replayed
    #: events. None until a pane attaches.
    executor = Instance(ProtocolExecutor)

    #: Debounce, echo and revision rules.
    model = Instance(ProtocolMirrorModel, ())

    #: Who is joined and who holds the input lock.
    lock_watch = Instance(InputLockWatch, ())

    #: This computer's name, as the input lock names its holder.
    host = Str()

    #: True while this side's edits and run controls count: on the laptop
    #: while it holds the input lock, on the portable while nobody does.
    in_charge = Property(Bool, observe="lock_watch.lock_host")

    #: Dirty state of the open protocol; None until a pane attaches, and
    #: nothing is sent or applied before then.
    protocol_state_tracker = Instance(PluggableProtocolStateTracker)

    #: Undo history, kept free of mirrored changes.
    protocol_history = Instance(ProtocolHistory)

    #: Returns (editable, structural): what this GUI lets its own user edit
    #: now. Gates a received change during a run.
    edit_policy = Callable()

    #: Runs a laptop's PROTOCOL_TREE_RUN_REQUEST here (GUI thread), given
    #: the request message.
    run_action = Callable()

    #: Send a message (payload dict); overridable in tests.
    publish_mirror = Callable()
    publish_request = Callable()
    publish_run_request = Callable()
    publish_run_state = Callable()
    publish_run_refused = Callable()

    #: Fired (GUI thread) on a joined laptop with why the portable did not
    #: run this laptop's run request.
    run_refused = Event(Str)

    #: Runs a callable on the GUI thread (``GUI.invoke_later``).
    schedule = Callable(GUI.invoke_later)

    #: Runs a callable on the GUI thread after a delay in ms
    #: (``GUI.invoke_after``).
    schedule_after = Callable(GUI.invoke_after)

    #: Whether this frontend can be joined: a portable (Raspberry Pi);
    #: overridable in tests.
    joinable = Callable(is_rpi)

    #: Monotonic clock source; overridable in tests.
    clock = Callable(time.monotonic)

    #: Whether this process joined a portable's MicroDrop; overridable in tests.
    joined = Callable(is_joined_remote)

    #: Listener actor for the mirror topics; None until declared.
    dramatiq_actor = Instance(dramatiq.Actor)

    #: Single-shot debounce timer, restarted on every change.
    _timer = Instance(QTimer)

    #: True while a received protocol is written into the tree.
    _applying = Bool(False)

    def _host_default(self):
        return this_host_name()

    def _publish_mirror_default(self):
        return protocol_tree_mirror_publisher.publish

    def _publish_request_default(self):
        return protocol_tree_mirror_request_publisher.publish

    def _publish_run_request_default(self):
        return protocol_tree_run_request_publisher.publish

    def _publish_run_state_default(self):
        return protocol_tree_run_state_publisher.publish

    def _publish_run_refused_default(self):
        return protocol_tree_run_refused_publisher.publish

    def _get_in_charge(self):
        lock_host = self.lock_watch.lock_host

        if self.joined():
            return lock_host == self.host

        return not lock_host

    def declare_listener(self):
        """Create the listener actor and, on a frontend a join concerns (a
        joined laptop, or a portable that can be joined), start watching the
        input lock; called once, at plugin start."""
        self.dramatiq_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=PROTOCOL_MIRROR_LISTENER_NAME,
            class_method=self._listener_routine,
        )

        if self.joined() or self.joinable():
            self.lock_watch.start()

        else:
            logger.debug("Protocol mirror: not joined nor joinable, lock not watched")

    def stop(self):
        """Stop watching the input lock and drop a pending send; called at
        plugin stop."""
        self.lock_watch.stop()
        self.model.due_at = None

        if self._timer is not None:
            self._timer.stop()

    def attach(
        self,
        protocol_state_tracker,
        protocol_history,
        edit_policy,
        executor,
        run_action,
    ):
        """Bind the pane's collaborators; mirroring starts here."""
        self.trait_set(
            protocol_state_tracker=protocol_state_tracker,
            protocol_history=protocol_history,
            edit_policy=edit_policy,
            executor=executor,
            run_action=run_action,
        )

    def _listener_routine(self, message, topic):
        """Dramatiq worker thread: hand each topic to its handler."""

        if topic == PROTOCOL_TREE_MIRROR:
            self.receive_protocol(message)

        elif topic == PROTOCOL_TREE_MIRROR_REQUEST:
            self.answer_request(message)

        elif topic == PROTOCOL_TREE_RUN_REQUEST:
            self.receive_run_request(message)

        elif topic == PROTOCOL_TREE_RUN_STATE:
            self.receive_run_state(message)

        elif topic == PROTOCOL_TREE_RUN_REFUSED:
            self.receive_run_refusal(message)

        elif topic == REMOTE_JOIN_RESYNC_REQUEST:
            self.receive_resync_request(message)

    def _sender_holds_lock(self, host):
        """Portable side: whether ``host`` holds the input lock now (a fresh
        read, so a lock just overridden on the touchscreen counts)."""
        return bool(host) and self.lock_watch.read_lock_host() == host

    # ------------------------------------------------- protocol: sending

    @observe("manager:cell_changed, manager:rows_changed", dispatch="ui")
    def _on_protocol_changed(self, event):
        # With nobody joined there is no one to send to: no debounce, no
        # snapshot, no hash.
        if (
            self._applying
            or self.protocol_state_tracker is None
            or not self._join_present()
        ):
            return

        self.model.note_change(self.clock())
        self._arm_timer()

    @observe("in_charge", dispatch="ui")
    def _on_in_charge_changed(self, event):
        # A change of hands sends nothing: the laptop already shows the
        # portable's protocol, and the side in charge starts afresh. A
        # laptop protocol a run held back goes too: it was taken from the
        # previous holder.
        logger.info(f"Protocol mirror: this side in charge: {event.new}")
        self.model.due_at = None

        if self.model.deferred is not None:
            logger.info(
                f"Protocol mirror: dropped deferred revision "
                f"{self.model.deferred.revision[:8]}, the input lock changed hands"
            )
            self.model.deferred = None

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
        if self.model.claim_due(self.clock()) and self._join_present():
            self.publish_protocol()

    def _join_present(self):
        """Whether a join concerns this tree now: it is a joined laptop, or
        a computer holds this portable's join lease."""
        return self.joined() or bool(self.lock_watch.lease_host)

    def _may_send(self):
        """The laptop sends while in charge; the portable while joined."""

        if self.joined():
            return self.in_charge

        return bool(self.lock_watch.lease_host)

    def publish_protocol(self, answer_to=None, force=False):
        """Send the protocol to the other side: after a settled edit when it
        changed and this side may, or always when ``force``d or answering
        ``answer_to``'s request."""
        snapshot = snapshot_protocol(self.manager)
        revision = protocol_revision(snapshot)

        if answer_to is None and not force:
            verdict = self.model.publish_verdict(revision, self._may_send())

            if verdict != SEND:
                logger.debug(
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
                "host": self.host,
                "revision": revision,
                "protocol": json.dumps(self.manager.to_json()),
                "protocol_name": protocol_name,
                "answer_to": answer_to,
            }
        )

    def receive_resync_request(self, message):
        """Ask the portable for its protocol again once this joined laptop's
        link to it is back."""
        request = RemoteJoinResyncRequestMessage.model_validate_json(message)

        if not is_other_process(request.origin):
            self.request_protocol()

    def request_protocol(self):
        """Ask the portable for its protocol when this process joined it."""

        if not self.joined():
            return

        logger.info(f"Protocol mirror request sent: origin {self.model.origin}")
        self.publish_request({"origin": self.model.origin})

    # ----------------------------------------------- protocol: receiving

    def receive_protocol(self, message):
        """Queue the other side's protocol for the GUI thread."""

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
            f"{mirror.revision[:8]} from {mirror.host}, origin {mirror.origin}"
        )
        # The laptop takes what the portable sends; the portable only what
        # the lock holder sends.
        allowed = self.joined() or self._sender_holds_lock(mirror.host)
        self.schedule(self.apply_mirror, mirror, allowed)

    def answer_request(self, message):
        """Send this tree's protocol to the laptop that asked for it. A
        joined laptop never answers: the portable's protocol is the one."""

        try:
            request = ProtocolTreeMirrorRequestMessage.model_validate_json(message)

        except ValidationError as exc:
            logger.warning(f"Protocol mirror: bad request dropped: {exc}")

            return

        if request.origin == self.model.origin or self.joined():
            return

        logger.info(f"Protocol mirror request answered: asked by {request.origin}")
        self.schedule(self.publish_protocol, request.origin)

    def apply_mirror(self, mirror, sender_allowed=True):
        """Show ``mirror``'s protocol here (GUI thread), unless this tree
        already shows it, must not take it, or must not take it now."""

        if self.protocol_state_tracker is None:
            logger.info("Protocol mirror skipped: the protocol pane is not up yet")

            return

        snapshot = snapshot_protocol(self.manager)
        local_revision = protocol_revision(snapshot)
        verdict = self.model.receive_verdict(
            mirror, local_revision, sender_allowed, self.in_charge
        )

        if verdict != APPLY:
            if verdict == SAME:
                self.model.shared_revision = local_revision
                self.model.note_matched(mirror.revision, local_revision)

            logger.info(
                f"Protocol mirror skipped ({verdict}): revision {mirror.revision[:8]}"
            )

            return

        source = json.loads(snapshot)
        target = json.loads(mirror.protocol)

        if not self.joined() and not self._allowed_now(source, target):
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

        self.model.shared_revision = protocol_revision(snapshot_protocol(self.manager))
        self.model.note_matched(mirror.revision, self.model.shared_revision)

        logger.info(
            f"Protocol mirror applied: '{mirror.protocol_name}' revision "
            f"{mirror.revision[:8]} from {mirror.host}"
        )

        if self.joined():
            # The laptop shows the portable's protocol: named after it, with
            # no file of its own for Save or AutoSave to overwrite.
            tracker.reset()
            tracker.protocol_name = mirror.protocol_name or tracker.protocol_name
            tracker.reseed_baseline(self.manager)

            return

        if not was_modified:
            tracker.reseed_baseline(self.manager)

        # The portable sends back what the laptop's protocol left here (an
        # edit of its own made meanwhile included); the laptop skips it
        # when it already shows that.
        self.publish_protocol(force=True)

    @observe("protocol_state_tracker:is_active", dispatch="ui")
    def _on_run_state_changed(self, event):
        """Apply the change a run held back once it ends."""
        mirror = self.model.deferred

        if event.new or mirror is None:
            return

        self.model.deferred = None
        logger.info(f"Protocol mirror: run ended, applying {mirror.revision[:8]}")

        # After the run's own end-of-run handlers have settled.
        self.schedule(self._apply_deferred, mirror)

    def _apply_deferred(self, mirror):
        """Apply a protocol a run held back, if its sender still holds the
        input lock: one overridden meanwhile must not replace this tree."""
        self.apply_mirror(mirror, self._sender_holds_lock(mirror.host))

    # ------------------------------------------------------ run controls

    def forward_run_action(self, action, **params):
        """Laptop: send a run control to the portable, while in charge."""

        if not self.in_charge:
            logger.info(f"Run request '{action}' not sent: the portable is in charge")

            return

        if action == RUN_ACTION_START:
            params["revision"] = self._flush_for_run()

        logger.info(f"Run request sent: {action} {params}")
        self.publish_run_request(
            {"origin": self.model.origin, "host": self.host, "action": action, **params}
        )

    def _flush_for_run(self):
        """Laptop: send an edit still waiting out its debounce now, and
        return the revision the portable must show to run this protocol."""
        local_revision = protocol_revision(snapshot_protocol(self.manager))

        if (
            self.model.due_at is not None
            or local_revision != self.model.shared_revision
        ):
            self.model.due_at = None

            if self._timer is not None:
                self._timer.stop()

            logger.info(
                f"Protocol mirror: sending revision {local_revision[:8]} before Run"
            )
            self.publish_protocol(force=True)

        return self.model.run_revision(local_revision)

    def receive_run_request(self, message):
        """Portable: run a laptop's run control, if it holds the lock."""

        try:
            request = ProtocolTreeRunRequestMessage.model_validate_json(message)

        except ValidationError as exc:
            logger.warning(f"Run request: bad message dropped: {exc}")

            return

        if self.joined() or request.origin == self.model.origin:
            return

        if not self._sender_holds_lock(request.host):
            logger.warning(
                f"Run request '{request.action}' from {request.host} refused: it "
                "does not hold the input lock"
            )

            return

        if self.run_action is None:
            logger.info("Run request skipped: the protocol pane is not up yet")

            return

        logger.info(f"Run request received: {request.action} from {request.host}")
        self.schedule(
            self._run_when_shown, request, self.clock() + RUN_REQUEST_PROTOCOL_WAIT_S
        )

    def _run_when_shown(self, request, deadline):
        """Portable (GUI thread): run a laptop's run control; a start only
        once this tree shows the protocol it was pressed on. Its mirror
        travels apart from the request, so wait for it until ``deadline``,
        then refuse."""

        if request.action != RUN_ACTION_START:
            self.run_action(request)

            return

        local_revision = protocol_revision(snapshot_protocol(self.manager))

        if self.model.shows(request.revision, local_revision):
            self.run_action(request)

            return

        if self.clock() < deadline:
            self.schedule_after(
                RUN_REQUEST_PROTOCOL_CHECK_MS, self._run_when_shown, request, deadline
            )

            return

        logger.warning(
            f"Run request from {request.host} refused: it was pressed on revision "
            f"{request.revision[:8]}, this tree shows {local_revision[:8]}"
        )
        self.publish_run_refused(
            {
                "origin": self.model.origin,
                "answer_to": request.origin,
                "action": request.action,
                "reason": RUN_REFUSED_DIFFERENT_PROTOCOL,
            }
        )

    def receive_run_refusal(self, message):
        """Laptop: queue the portable's refusal of this tree's run request."""

        if not self.joined():
            return

        try:
            refusal = ProtocolTreeRunRefusedMessage.model_validate_json(message)

        except ValidationError as exc:
            logger.warning(f"Run refusal: bad message dropped: {exc}")

            return

        if refusal.answer_to != self.model.origin:
            return

        logger.warning(
            f"Run request '{refusal.action}' refused by the portable: {refusal.reason}"
        )
        self.schedule(self._announce_refusal, refusal.reason)

    def _announce_refusal(self, reason):
        self.run_refused = reason

    # --------------------------------------------------------- run state

    @observe(f"executor:signals:[{', '.join(MIRRORED_EXECUTOR_EVENTS)}]")
    def _on_executor_event(self, event):
        """Portable: send each executor event to the joined laptop (any
        thread; the executor sets them from its worker)."""

        if self.joined() or not self.lock_watch.lease_host:
            return

        try:
            payload = json.dumps(encode_event_value(event.new))

        except (TypeError, ValueError) as exc:
            logger.warning(f"Run state {event.name} not sent: {exc}")

            return

        run_paths = None

        if event.name in _RUN_SCOPE_EVENTS and self.executor.run_paths is not None:
            run_paths = [list(path) for path in self.executor.run_paths]

        log = logger.info if event.name in _RUN_LIFECYCLE_EVENTS else logger.debug
        log(f"Run state sent: {event.name} {payload}")

        self.publish_run_state(
            {
                "origin": self.model.origin,
                "event": event.name,
                "payload": payload,
                "run_paths": run_paths,
            }
        )

    def receive_run_state(self, message):
        """Laptop: queue the portable's executor event for the GUI thread."""

        if not self.joined():
            return

        try:
            state = ProtocolTreeRunStateMessage.model_validate_json(message)

        except ValidationError as exc:
            logger.warning(f"Run state: bad message dropped: {exc}")

            return

        if state.event not in MIRRORED_EXECUTOR_EVENTS:
            logger.warning(f"Run state: unknown event {state.event} dropped")

            return

        self.schedule(self.replay_run_state, state)

    def replay_run_state(self, state):
        """Laptop: set the portable's executor event on this GUI's executor
        signals, so its status display follows the portable's run."""

        if self.executor is None:
            logger.info(f"Run state {state.event} skipped: the pane is not up yet")

            return

        try:
            value = decode_event_value(
                json.loads(state.payload), self.manager.get_row_by_uuid
            )

        except KeyError as exc:
            logger.warning(f"Run state {state.event} skipped: no row {exc} here")

            return

        if state.event in _RUN_SCOPE_EVENTS:
            self.executor.run_paths = (
                None
                if state.run_paths is None
                else [tuple(path) for path in state.run_paths]
            )

        log = logger.info if state.event in _RUN_LIFECYCLE_EVENTS else logger.debug
        log(f"Run state replayed: {state.event}")

        setattr(self.executor.signals, state.event, value)
