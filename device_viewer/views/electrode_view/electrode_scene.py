# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Enthought library imports.
from pyface.qt.QtCore import QPointF
from pyface.qt.QtGui import QKeyEvent
from pyface.qt.QtWidgets import QGraphicsScene, QGraphicsSceneContextMenuEvent

# Local imports.
from ...services.electrode_interaction_service import (
    ElectrodeInteractionControllerService,
)
from .electrodes_view_base import EditableChannelTextItem

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ElectrodeScene(QGraphicsScene):
    """
    Class to handle electrode view scene using elements contained in the electrode
    layer. Handles identifying mouse action across the scene.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._interaction_service: "ElectrodeInteractionControllerService" = None

    @property
    def interaction_service(self):
        #: The service handling electrode interactions
        return self._interaction_service

    @interaction_service.setter
    def interaction_service(
        self, interaction_service: ElectrodeInteractionControllerService
    ):
        self._interaction_service = interaction_service

    def get_item_under_mouse(self, coordinates: QPointF, object_type):
        """
        Searches for an object with type object_type in the scene at coordinates.
        This will be able to find items at lower z indexes.
        """
        # Because QGraphicsScene is so primitive, we need to manually get item
        # under the mouse click via coordinates since we can't use signals
        # (QGraphicsItem is not a QObject). Event bubbling (using the
        # mousePressEvent from the ElectrodeView) has some strange behaviour,
        # so this approach is used instead.
        items = self.items(coordinates, deviceTransform=self.views()[0].transform())

        for item in items:
            if isinstance(item, object_type):
                return item

        return None

    def _is_editing_channel_label(self):
        focus_item = self.focusItem()

        return isinstance(focus_item, EditableChannelTextItem) and focus_item.editing

    def _live_interaction_service(self):
        """Return the bound interaction service, or None while there is none
        to handle input: before the first device is shown, and while a
        device reload builds the next service after cleaning up the old
        one (Qt delivers events then, e.g. the mouse move a view rotate
        synthesizes under the cursor)."""
        service = self.interaction_service

        if service is None or service.model is None:
            return None

        return service

    def keyPressEvent(self, event: QKeyEvent) -> None:
        service = self._live_interaction_service()

        # While a channel label is being edited, let the focused text item
        # consume keys instead of the global electrode key handler (which would
        # otherwise step electrodes, toggle pan on Space, etc.).
        if service is None or self._is_editing_channel_label():
            super().keyPressEvent(event)
            return

        if service.handle_key_press_event(event):
            event.accept()
            return

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        service = self._live_interaction_service()

        if service is not None and not self._is_editing_channel_label():
            service.handle_key_release_event(event)

        super().keyReleaseEvent(event)

    def mousePressEvent(self, event):
        """Handle the start of a mouse click event."""
        service = self._live_interaction_service()

        if service is None:
            super().mousePressEvent(event)
            return

        # In channel-edit mode a click on an electrode enters inline label
        # editing. When it starts a fresh edit the press is consumed, so the
        # whole-value selection isn't cleared by caret placement; clicks inside
        # the field already being edited fall through to Qt for caret/drag.
        started_edit = service.handle_channel_label_press(event)
        service.handle_mouse_press_event(event)

        if started_edit:
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """Handle the dragging motion."""
        service = self._live_interaction_service()

        if service is not None:
            service.handle_mouse_move_event(event)

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        """Finalize the drag operation."""
        service = self._live_interaction_service()

        if service is not None:
            service.handle_mouse_release_event(event)

        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        service = self._live_interaction_service()

        if service is None or not service.handle_scene_wheel_event(event):
            super().wheelEvent(event)

    def contextMenuEvent(self, event: QGraphicsSceneContextMenuEvent):
        service = self._live_interaction_service()

        if service is not None:
            service.handle_context_menu_event(event)

        return super().contextMenuEvent(event)
