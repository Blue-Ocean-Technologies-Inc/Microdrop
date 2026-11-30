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
is loaded. It applies under the publish controller's suppression: nothing
is sent back and no undo step is recorded. The applied change then
persists the receiver's own way (the Pi's app_globals, SVG zones layer
and preferences; a joined laptop's guards keep it off the Pi's
app_globals, and each machine's opacities go to its own preferences).

A joined laptop asks for the portable's layout after each device load, so
it opens showing the Pi's routes, zones and opacities instead of its own.
"""

# Enthought library imports.
from pyface.api import GUI
from traits.api import Dict, HasTraits, Instance, Int, Str, observe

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

    def traits_init(self):
        # The opacities loaded from preferences are taken as shown, so a
        # change that leaves them as they were (the video row following
        # the camera) sends nothing.
        self._shown_sha256["alpha"] = snapshot_sha256(self._snapshot("alpha"))

    def _origin(self):
        return str(self.model.uuid)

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
        ``force``, only when it differs from what was last sent or shown."""
        device_sha256 = self.device_mirror.device_sha256

        if not device_sha256 and domain in DEVICE_LAYOUT_MIRROR_DOMAINS:
            logger.debug(f"Layout mirror not sent: {domain}, no device loaded")

            return

        snapshot = self._snapshot(domain)
        sha256 = snapshot_sha256(snapshot)

        if not force and sha256 == self._shown_sha256.get(domain):
            logger.debug(f"Layout mirror not sent: {domain} ({sha256[:8]}) unchanged")

            return

        self._shown_sha256[domain] = sha256

        logger.info(
            f"Layout mirror sent: {domain} ({sha256[:8]}) on device "
            f"{device_sha256[:8]}, origin {self._origin()}"
        )
        layout_mirror_publisher.publish(
            {
                "origin": self._origin(),
                "domain": domain,
                "device_sha256": device_sha256,
                "sha256": sha256,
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
        portable for its layout."""

        for domain in DEVICE_LAYOUT_MIRROR_DOMAINS:
            self._change_counts[domain] = self._change_counts.get(domain, 0) + 1
            self._shown_sha256[domain] = snapshot_sha256(self._snapshot(domain))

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
        """Apply ``mirror`` unless this viewer already shows that content
        or, for a device domain, has another device loaded."""
        device_sha256 = self.device_mirror.device_sha256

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
        GUI.invoke_later(self.send_all_layouts)
