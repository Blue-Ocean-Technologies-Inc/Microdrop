# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Decision rules for the protocol mirror between a portable's GUI and the
laptop joined to it.

Qt-free and clock-free: every time-dependent method takes ``now`` (a
monotonic timestamp), so the debounce is unit-testable against a fake
clock. The controller owns the timer, the messages and the tree; this model
only decides whether to send, apply, skip or hold back.

Exactly one side is in charge (the laptop while it holds the portable's
input lock, the portable otherwise) and only it sends its edits. Echo is
stopped twice over: a tree ignores its own ``origin``, and it never sends a
revision both sides already agree on (``shared_revision``: the last one
sent or applied here), so changes an apply sets off are not sent back.
"""

# Standard library imports.
import hashlib
import uuid

# Enthought library imports.
from traits.api import Float, HasTraits, Instance, Str, Union

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    PROTOCOL_MIRROR_DEBOUNCE_S,
    ProtocolTreeMirrorMessage,
)
from pluggable_protocol_tree.models.row import BaseRow

#: ``publish_verdict`` / ``receive_verdict`` outcomes.
SEND = "send"
APPLY = "apply"
OWN = "own"
SAME = "same"
NOT_IN_CHARGE = "not in charge"
NOT_LOCK_HOLDER = "sender does not hold the input lock"
LOCAL_EDIT_PENDING = "a local edit is still to be sent"


def protocol_revision(snapshot):
    """Return the revision of a protocol snapshot (``snapshot_protocol``)."""
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()


def encode_event_value(value):
    """Return an executor event's value in JSON-ready form: rows become
    ``{"row": <uuid>}``, tuples lists."""

    if isinstance(value, BaseRow):
        return {"row": value.uuid}

    if isinstance(value, (tuple, list)):
        return [encode_event_value(item) for item in value]

    return value


def decode_event_value(value, row_by_uuid):
    """Invert ``encode_event_value``: lists become tuples, ``{"row": uuid}``
    the row ``row_by_uuid`` finds. Raise KeyError for a row it does not."""

    if isinstance(value, dict) and set(value) == {"row"}:
        row = row_by_uuid(value["row"])

        if row is None:
            raise KeyError(value["row"])

        return row

    if isinstance(value, list):
        return tuple(decode_event_value(item, row_by_uuid) for item in value)

    return value


class ProtocolMirrorModel(HasTraits):
    #: Marks this tree's messages, so it skips its own.
    origin = Str()

    #: Quiet period after the last change before the mirror is sent.
    debounce_s = Float(PROTOCOL_MIRROR_DEBOUNCE_S)

    #: Monotonic time the pending send is due at; None when nothing is pending.
    due_at = Union(None, Float)

    #: The revision both sides last agreed on: the last one sent or applied.
    shared_revision = Str()

    #: A received mirror held back by a run here, applied when it ends.
    deferred = Instance(ProtocolTreeMirrorMessage)

    #: The other side's revision this tree last took (applied, or found it
    #: already showed), and this tree's own revision right after: the two
    #: differ when the sides' columns do, yet show the same protocol.
    matched_peer_revision = Str()
    matched_local_revision = Str()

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

    def publish_verdict(self, revision, in_charge):
        """Return SEND, or why a settled edit at ``revision`` is not sent."""

        if not in_charge:
            return NOT_IN_CHARGE

        if revision == self.shared_revision:
            return SAME

        return SEND

    # --- receiving -----------------------------------------------------

    def receive_verdict(self, mirror, local_revision, sender_allowed, in_charge):
        """Return APPLY, or why ``mirror`` is not applied to a tree showing
        ``local_revision``. ``sender_allowed``: the sender may change this
        tree; ``in_charge``: this side's edits win over what it receives."""

        if mirror.origin == self.origin:
            return OWN

        if not sender_allowed:
            return NOT_LOCK_HOLDER

        if mirror.revision == local_revision:
            return SAME

        if in_charge and self.due_at is not None:
            # This side's own edit goes out next and the other side echoes
            # the result back; applying this older one would undo the edit.
            return LOCAL_EDIT_PENDING

        return APPLY

    def note_matched(self, peer_revision, local_revision):
        """Record that this tree, at ``local_revision``, shows the other
        side's ``peer_revision``."""
        self.trait_set(
            matched_peer_revision=peer_revision,
            matched_local_revision=local_revision,
        )

    # --- runs ----------------------------------------------------------

    def run_revision(self, local_revision):
        """Laptop: return the revision a run request names for a tree at
        ``local_revision``: the portable's, while this tree still shows what
        it last took from it, else this tree's own (just sent)."""

        if self.matched_peer_revision and local_revision == self.matched_local_revision:
            return self.matched_peer_revision

        return local_revision

    def shows(self, revision, local_revision):
        """Portable: return whether a tree at ``local_revision`` shows the
        protocol at ``revision`` (its own, or the laptop's it last took and
        has not changed since)."""

        if not revision:
            return False

        if revision == local_revision:
            return True

        return (
            revision == self.matched_peer_revision
            and local_revision == self.matched_local_revision
        )

    @staticmethod
    def apply_allowed(editable, structural, same_shape):
        """Return whether a change may be applied now, given what this GUI
        lets its own user edit (``editable`` cell values, ``structural``
        add/delete/move) and whether the change keeps the tree's shape."""
        return structural or (editable and same_shape)
