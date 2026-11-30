# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Mirror the device viewer's layout — routes, zones, user-disabled
channels and layer opacities — between frontends sharing one Redis: a
laptop joined to a portable DropBot and the Pi's own GUI.

Each domain is sent whole as DEVICE_VIEWER_LAYOUT_MIRROR once a local
change settles (LAYOUT_MIRROR_DEBOUNCE_MS), with the sender's device hash
and the snapshot's content hash. A receiver applies it only when it shows
something else and, for a device domain, only with the same device
loaded; the opacities are a display preference and follow whatever device
is loaded. Routes apply only to the same protocol step, or free mode, as
the sender's. Each message carries the domain's revision: a viewer applies
only one above what it shows, ties going to the higher origin, so edits
made on both sides at once settle on one of them on both. It applies under
the publish controller's suppression: nothing is sent back and no undo step
is recorded. The applied change then persists the receiver's own way (the
Pi's app_globals, SVG zones layer and preferences; a joined laptop's guards
keep it off the Pi's app_globals, and each machine's opacities go to its
own preferences).

A joined laptop asks for the portable's layout after each device load, so
it opens showing the Pi's routes, zones and opacities instead of its own.
Nothing is debounced, hashed or sent while no other frontend can be
mirroring this one (the device mirror's ``peer_check``), except in answer
to a request.
"""

# Enthought library imports.
from pyface.api import GUI
from traits.api import Dict, HasTraits, Instance, Int, Str, Tuple, observe

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote

# Local imports.
from ..consts import (
    DEVICE_LAYOUT_MIRROR_DOMAINS,
    LAYOUT_MIRROR_DEBOUNCE_MS,
    LAYOUT_MIRROR_DOMAINS,
    LayoutMirrorMessage,
    LayoutMirrorRequestMessage,
    layout_mirror_publisher,
    layout_mirror_request_publisher,
)
from ..default_settings import video_key
from ..models.main_model import DeviceViewMainModel
from ..utils.layout_mirror import same_device, snapshot_sha256
from .device_mirror_controller import DeviceMirrorController
from .device_viewer_publish_controller import DeviceViewerPublishController

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class LayoutMirrorController(HasTraits):
    """Send this viewer's routes, zones, disabled channels and layer
    opacities to the other viewers and show theirs."""

    #: Device view model whose layout is mirrored; its uuid marks this
    #: viewer's messages.
    model = Instance(DeviceViewMainModel)

    #: Its suppression applies a received layout without republishing it,
    #: and marks changes this viewer did not make (protocol display).
    publish_controller = Instance(DeviceViewerPublishController)

    #: Knows which device this viewer shows, by content hash.
    device_mirror = Instance(DeviceMirrorController)

    #: Domain -> hash of the snapshot this viewer last sent, applied or
    #: loaded: a settled change equal to it is not sent.
    _shown_sha256 = Dict(Str, Str)

    #: Domain -> count of its changes; a debounced send goes out only if
    #: no later change followed it.
    _change_counts = Dict(Str, Int)

    #: Domain -> (revision, origin) of the state last sent or applied.
    _revisions = Dict(Str, Tuple(Int, Str))

    def traits_init(self):
        # The opacities loaded from preferences are taken as shown, so a
        # change that leaves them as they were (the video row following
        # the camera) sends nothing.
        self._shown_sha256["alpha"] = snapshot_sha256(self._snapshot("alpha"))

    def _origin(self):
        return str(self.model.uuid)

    def _step_id(self):
        return self.model.step_id or ""

    def _peer_present(self):
        return self.device_mirror.peer_check.peer_present()

    # ---------------------------------------------------------- domains

    def _snapshot(self, domain):
        if domain == "routes":
            return self.model.routes.mirror_snapshot()

        if domain == "zones":
            return self.model.zones.mirror_snapshot()

        if domain == "alpha":
            return self._alpha_snapshot()

        return sorted(self.model.electrodes.user_disabled_channels)

    def _alpha_snapshot(self):
        """Return each opacity row's values by key. The video row's
        visibility is left out: it follows this machine's own camera."""
        snapshot = {}

        for alpha_value in self.model.alpha_map:
            values = {"alpha": alpha_value.alpha}

            if alpha_value.key != video_key:
                values["visible"] = alpha_value.visible

            snapshot[alpha_value.key] = values

        return snapshot

    def _apply_snapshot(self, domain, snapshot):
        if domain == "routes":
            self.model.routes.apply_mirror_snapshot(snapshot)

        elif domain == "zones":
            self.model.zones.apply_mirror_snapshot(snapshot)

        elif domain == "alpha":
            # Rows of layers this viewer lacks are left out.
            for alpha_value in self.model.alpha_map:
                if alpha_value.key in snapshot:
                    alpha_value.trait_set(**snapshot[alpha_value.key])

        else:
            self.model.electrodes.user_disabled_channels = set(snapshot)

    # ---------------------------------------------------- local changes

    @observe("model:routes:layers.items.route.route.items")
    @observe("model:routes:layers:items:color")
    def _routes_changed(self, event):
        self._local_change("routes")

    @observe(
        "model:zones:[regions, regions.items, regions:items:electrode_ids.items, "
        "regions:items:zone_id, regions:items:visible, zone_types, "
        "zone_types.items, zone_types:items:name, zone_types:items:color]"
    )
    def _zones_changed(self, event):
        self._local_change("zones")

    @observe("model:electrodes:user_disabled_channels.items")
    def _disabled_channels_changed(self, event):
        self._local_change("disabled_channels")

    @observe("model:alpha_map:items:[alpha, visible]")
    def _alpha_changed(self, event):
        self._local_change("alpha")

    def _local_change(self, domain):
        """Send ``domain`` once its changes settle, unless this change is
        being applied from elsewhere (a mirror or a protocol display)."""

        if self.publish_controller._disable_state_messages:
            return

        if not self._peer_present():
            return

        change_count = self._change_counts.get(domain, 0) + 1
        self._change_counts[domain] = change_count

        GUI.invoke_after(
            LAYOUT_MIRROR_DEBOUNCE_MS, self._send_if_settled, domain, change_count
        )

    def _send_if_settled(self, domain, change_count):

        if change_count == self._change_counts.get(domain):
            self.send_layout(domain)

    # ---------------------------------------------------------- sending

    def send_layout(self, domain, force=False):
        """Send ``domain``'s whole state to the other viewers; without
        ``force``, only when another frontend can be mirroring this one and
        the state differs from what was last sent or shown."""
        device_sha256 = self.device_mirror.device_sha256

        if not (force or self._peer_present()):
            logger.debug(f"Layout mirror not sent: {domain}, nobody mirrors")

            return

        if not device_sha256 and domain in DEVICE_LAYOUT_MIRROR_DOMAINS:
            logger.debug(f"Layout mirror not sent: {domain}, no device loaded")

            return

        snapshot = self._snapshot(domain)
        sha256 = snapshot_sha256(snapshot)

        if not force and sha256 == self._shown_sha256.get(domain):
            logger.debug(f"Layout mirror not sent: {domain} ({sha256[:8]}) unchanged")

            return

        self._shown_sha256[domain] = sha256
        revision = self._revisions.get(domain, (0, ""))[0] + 1
        self._revisions[domain] = (revision, self._origin())

        logger.info(
            f"Layout mirror sent: {domain} ({sha256[:8]}) revision {revision} on "
            f"device {device_sha256[:8]}, origin {self._origin()}"
        )
        layout_mirror_publisher.publish(
            {
                "origin": self._origin(),
                "domain": domain,
                "device_sha256": device_sha256,
                "sha256": sha256,
                "revision": revision,
                "step_id": self._step_id(),
                "snapshot": snapshot,
            }
        )

    def send_all_layouts(self):
        """Send every domain, changed or not (the answer to a request)."""

        for domain in LAYOUT_MIRROR_DOMAINS:
            self.send_layout(domain, force=True)

    @observe("device_mirror:device_sha256")
    def _device_changed(self, event):
        # Set on a device mirror's thread too: follow it on the GUI thread.
        GUI.invoke_later(self._follow_device)

    def _follow_device(self):
        """Take the newly loaded device's layout as already shown, so the
        load's own changes are not sent; a joined laptop then asks the
        portable for its layout. With nobody mirroring nothing is hashed:
        what was shown before is forgotten instead."""
        peer_present = self._peer_present()

        for domain in DEVICE_LAYOUT_MIRROR_DOMAINS:
            self._change_counts[domain] = self._change_counts.get(domain, 0) + 1

            if peer_present:
                self._shown_sha256[domain] = snapshot_sha256(self._snapshot(domain))

            else:
                self._shown_sha256.pop(domain, None)

        if self.device_mirror.device_sha256 and is_joined_remote():
            self.request_layout()

    def request_layout(self):
        logger.info(f"Layout mirror request sent: origin {self._origin()}")
        layout_mirror_request_publisher.publish({"origin": self._origin()})

    # -------------------------------------------------------- receiving

    def receive_layout(self, message):
        """Show another viewer's layout domain here. Called on the Dramatiq
        worker thread; checked and applied on the GUI thread."""
        mirror = LayoutMirrorMessage.model_validate_json(message)

        if mirror.origin == self._origin():
            return

        logger.info(
            f"Layout mirror received: {mirror.domain} ({mirror.sha256[:8]}) on "
            f"device {mirror.device_sha256[:8]}, origin {mirror.origin}"
        )
        GUI.invoke_later(self.apply_layout, mirror)

    def apply_layout(self, mirror):
        """Apply ``mirror`` unless this viewer shows a later revision, or
        already that content, or for a device domain another device, or for
        routes another step's or free mode's."""
        stamp = (mirror.revision, mirror.origin)
        shown_stamp = self._revisions.get(mirror.domain, (0, ""))

        if stamp <= shown_stamp:
            logger.debug(
                f"Layout mirror skipped: {mirror.domain} revision {stamp} is not "
                f"after the shown {shown_stamp}"
            )

            return

        # Taken even when skipped below: the next send must outrank it.
        self._revisions[mirror.domain] = stamp
        device_sha256 = self.device_mirror.device_sha256
        step_id = self._step_id()

        if mirror.domain == "routes" and mirror.step_id != step_id:
            logger.debug(
                f"Layout mirror skipped: routes are for step "
                f"{mirror.step_id or '(free mode)'}, this viewer shows "
                f"{step_id or '(free mode)'}"
            )

            return

        if mirror.domain in DEVICE_LAYOUT_MIRROR_DOMAINS and not same_device(
            mirror.device_sha256, device_sha256
        ):
            logger.debug(
                f"Layout mirror skipped: {mirror.domain} is for device "
                f"{mirror.device_sha256[:8]}, {device_sha256[:8] or 'none'} "
                "is loaded here"
            )

            return

        shown_sha256 = snapshot_sha256(self._snapshot(mirror.domain))
        self._shown_sha256[mirror.domain] = mirror.sha256

        if mirror.sha256 == shown_sha256:
            logger.info(
                f"Layout mirror skipped: {mirror.domain} ({mirror.sha256[:8]}) "
                "is already shown here"
            )

            return

        # Not republished to the other views, the protocol or the hardware,
        # and not recorded for undo.
        with self.publish_controller.suppressed_publishing():
            self._apply_snapshot(mirror.domain, mirror.snapshot)

        logger.info(
            f"Layout mirror applied: {mirror.domain} ({mirror.sha256[:8]}), "
            "not sent back"
        )

    def answer_request(self, message):
        """Send this portable's layout to the joined laptop that asked.
        Called on the Dramatiq worker thread."""
        request = LayoutMirrorRequestMessage.model_validate_json(message)

        if request.origin == self._origin() or is_joined_remote():
            return

        logger.info(f"Layout mirror request answered: asked by {request.origin}")
        self.device_mirror.peer_check.note_peer()
        GUI.invoke_later(self.send_all_layouts)
