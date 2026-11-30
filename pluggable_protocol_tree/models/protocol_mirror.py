# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Decision rules for the protocol mirror between two GUIs on one Redis.

Qt-free and clock-free: every time-dependent method takes ``now`` (a
monotonic timestamp), so the debounce and the join wait are unit-testable
against a fake clock. The controller owns the timer, the messages and the
tree; this model only decides whether to send, apply, skip or hold back.

Echo is stopped twice over: a tree ignores its own ``origin``, and it never
sends a revision both sides already agree on (``shared_revision``: the last
one sent or applied here), so changes an apply sets off are not sent back.
"""

# Standard library imports.
import hashlib
import uuid

# Enthought library imports.
from traits.api import Bool, Float, HasTraits, Instance, Str, Union

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    PROTOCOL_MIRROR_ANSWER_TIMEOUT_S,
    PROTOCOL_MIRROR_DEBOUNCE_S,
    ProtocolTreeMirrorMessage,
)

#: ``publish_verdict`` / ``receive_verdict`` outcomes.
SEND = "send"
APPLY = "apply"
OWN = "own"
SAME = "same"
DETACHED = "detached"
AWAITING = "awaiting"


def protocol_revision(snapshot):
    """Return the revision of a protocol snapshot (``snapshot_protocol``)."""
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()


class ProtocolMirrorModel(HasTraits):
    #: Marks this tree's messages, so it skips its own.
    origin = Str()

    #: Quiet period after the last change before the mirror is sent.
    debounce_s = Float(PROTOCOL_MIRROR_DEBOUNCE_S)

    #: Monotonic time the pending send is due at; None when nothing is pending.
    due_at = Union(None, Float)

    #: The revision both sides last agreed on: the last one sent or applied.
    shared_revision = Str()

    #: Monotonic time a joining tree stops waiting for the answer to its
    #: request; None when it is not waiting.
    awaiting_answer_until = Union(None, Float)

    #: True once the user kept unsaved edits over the other side's protocol:
    #: the two then stay apart, nothing is sent or applied.
    detached = Bool(False)

    #: A received mirror held back by a run here, applied when it ends.
    deferred = Instance(ProtocolTreeMirrorMessage)

    def _origin_default(self):
        return uuid.uuid4().hex

    # --- sending -------------------------------------------------------

    def note_change(self, now):
        """Restart the debounce after a local protocol change."""
        self.due_at = now + self.debounce_s

    def seconds_until_due(self, now):
        """Return the wait before the pending send is due, or None."""
        if self.due_at is None:
            return None

        return max(0.0, self.due_at - now)

    def claim_due(self, now):
        """Return whether the debounced send should happen now."""

        if self.due_at is None or now < self.due_at:
            return False

        self.due_at = None

        return True

    def publish_verdict(self, revision, now):
        """Return SEND, or why a settled edit at ``revision`` is not sent."""

        if self.detached:
            return DETACHED

        if self.is_awaiting_answer(now):
            return AWAITING

        if revision == self.shared_revision:
            return SAME

        return SEND

    # --- receiving -----------------------------------------------------

    def start_awaiting(self, now, timeout_s=PROTOCOL_MIRROR_ANSWER_TIMEOUT_S):
        """Hold local edits back until the answer to a request arrives."""
        self.awaiting_answer_until = now + timeout_s

    def is_awaiting_answer(self, now):
        until = self.awaiting_answer_until

        return until is not None and now < until

    def stop_awaiting(self):
        self.awaiting_answer_until = None

    def receive_verdict(self, mirror, local_revision):
        """Return APPLY, or why ``mirror`` is not applied to a tree showing
        ``local_revision``."""

        if mirror.origin == self.origin:
            return OWN

        if self.detached:
            return DETACHED

        if mirror.revision == local_revision:
            return SAME

        return APPLY

    @staticmethod
    def apply_allowed(editable, structural, same_shape):
        """Return whether a change may be applied now, given what this GUI
        lets its own user edit (``editable`` cell values, ``structural``
        add/delete/move) and whether the change keeps the tree's shape."""
        return structural or (editable and same_shape)
