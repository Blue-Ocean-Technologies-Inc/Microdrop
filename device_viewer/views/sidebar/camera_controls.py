# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!


"""Sidebar section: camera feed controls, the Camera Properties window
button, camera alignment, layer opacity."""

# Enthought library imports.
from pyface.qt.QtWidgets import QHBoxLayout, QPushButton, QWidget
from traits.api import HasTraits, Instance, observe
from traitsui.api import UI

# Microdrop style imports.
from microdrop_style.button_styles import TEXT_BUTTON_STYLE

# Microdrop utils imports.
from microdrop_utils.item_view_fitting import fit_item_views
from microdrop_utils.remote_join import is_joined_remote

# Local imports.
from ...consts import (
    APPLY_ALIGNMENT_TO_PORTABLE_LABEL,
    APPLY_ALIGNMENT_TO_PORTABLE_TIP,
    CAMERA_PROPERTIES_LOADING_TEXT,
)
from ..alpha_view.alpha_table import alpha_table_view
from ..camera_control_view.properties_window import CameraPropertiesWindow
from ..camera_control_view.widget import CameraControlWidget
from .section import SizedSidebarSection, stack_widgets

#: The Camera Properties button's text, once the properties are in.
CAMERA_PROPERTIES_LABEL = "Camera Properties"


class CameraControlsSection(SizedSidebarSection):
    """The Camera Controls section and the parts the pane drives directly."""

    #: Camera feed, capture, and recording controls.
    camera_control_widget = Instance(CameraControlWidget)

    #: The non-modal Camera Properties window (focus, image controls).
    camera_properties_window = Instance(CameraPropertiesWindow)

    #: Opens the Camera Properties window; shown only while the selected
    #: camera has focus or image controls, and greyed out, saying so, while
    #: they are still being looked up.
    camera_properties_button = Instance(QPushButton)

    #: Layer opacity table UI; tall enough for every row, as wide as the
    #: sidebar.
    alpha_view_ui = Instance(UI)

    #: The camera alignment mirror (its portable_feed_active and
    #: apply_to_portable); None outside a joined laptop.
    alignment_mirror = Instance(HasTraits)

    #: Sends the portable feed's alignment to the portable; only on a
    #: joined laptop, enabled while the portable's camera feed runs.
    apply_to_portable_button = Instance(QPushButton)

    def apply_sizes(self, preferences):
        self.alpha_view_ui.control.setMaximumWidth(
            preferences.DEVICE_VIEWER_SIDEBAR_WIDTH
        )

    @observe(
        "camera_properties_button, "
        "camera_properties_window.camera_model.[focus.available,image_settings,"
        "camera_properties_loading]"
    )
    def _offer_camera_properties_when_controllable(self, event):
        window = self.camera_properties_window
        button = self.camera_properties_button

        if button is None or window is None:
            return

        model = window.camera_model
        loading = model.camera_properties_loading
        controllable = model.focus.available or bool(model.image_settings)

        # The button stands in for the loading line, so the row keeps its
        # place from the lookup's start to its outcome.
        button.setVisible(controllable or loading)
        button.setEnabled(not loading)
        button.setText(
            CAMERA_PROPERTIES_LOADING_TEXT if loading else CAMERA_PROPERTIES_LABEL
        )

        if not controllable and not loading:
            window.close()

    @observe("apply_to_portable_button, alignment_mirror:portable_feed_active")
    def _offer_apply_to_portable(self, event):

        if self.apply_to_portable_button is None or self.alignment_mirror is None:
            return

        self.apply_to_portable_button.setEnabled(
            self.alignment_mirror.portable_feed_active
        )


def build_camera_controls(
    model,
    video_item,
    scene,
    app_preferences,
    source_providers,
    on_align_camera,
    on_go_to_endpoint,
    frame_taps=None,
    alignment_mirror=None,
):
    """Build the Camera Controls section.

    Parameters
    ----------
    source_providers
        Callable returning the camera-source providers other plugins
        contribute.
    frame_taps
        Callable returning the camera frame taps other plugins contribute.
    on_align_camera, on_go_to_endpoint
        Handlers for the Align Camera and Go To Endpoint buttons.
    alignment_mirror
        The camera alignment mirror; on a joined laptop it adds the Apply
        to Portable button.
    """
    alpha_view_ui = model.edit_traits(view=alpha_table_view)

    # Every layer row shown: the sidebar already scrolls, and a nested
    # scroll area is awkward to drag on the portable's touchscreen.
    fit_item_views(alpha_view_ui.control)

    camera_control_widget = CameraControlWidget(
        model,
        video_item,
        scene,
        app_preferences,
        source_providers=source_providers,
        frame_taps=frame_taps,
    )

    camera_properties_window = CameraPropertiesWindow(
        camera_model=camera_control_widget.camera_model,
        controller=camera_control_widget.controller,
    )

    properties_widget = QWidget()
    properties_layout = QHBoxLayout(properties_widget)
    camera_properties_button = QPushButton(CAMERA_PROPERTIES_LABEL)
    camera_properties_button.setStyleSheet(TEXT_BUTTON_STYLE)
    camera_properties_button.setToolTip(
        "Focus, exposure and image controls of the selected camera"
    )
    camera_properties_button.clicked.connect(
        lambda: camera_properties_window.open(parent=camera_properties_button.window())
    )
    properties_layout.addWidget(camera_properties_button)

    # Camera Alignment: the manual per-device endpoint workflow.
    # Lives right under the camera-control button grid.
    alignment_widget = QWidget()
    alignment_layout = QHBoxLayout(alignment_widget)
    for label, handler, tip in (
        (
            "Align Camera",
            on_align_camera,
            "Place this device's endpoint on the SVG and drag the "
            "corner dots onto its outline in a captured camera frame",
        ),
        (
            "Go To Endpoint",
            on_go_to_endpoint,
            "Glide the marked points onto this device's saved endpoint",
        ),
    ):
        action_button = QPushButton(label)
        # The sidebar's theme stylesheet renders QPushButton text
        # in the Material Symbols icon font — these buttons carry
        # real words, so they get the text-button font override.
        action_button.setStyleSheet(TEXT_BUTTON_STYLE)
        action_button.setToolTip(tip)
        action_button.clicked.connect(handler)
        alignment_layout.addWidget(action_button, 1)

    apply_to_portable_button = None
    apply_widget = None

    if alignment_mirror is not None and is_joined_remote():
        apply_widget = QWidget()
        apply_layout = QHBoxLayout(apply_widget)
        apply_to_portable_button = QPushButton(APPLY_ALIGNMENT_TO_PORTABLE_LABEL)
        apply_to_portable_button.setStyleSheet(TEXT_BUTTON_STYLE)
        apply_to_portable_button.setToolTip(APPLY_ALIGNMENT_TO_PORTABLE_TIP)
        apply_to_portable_button.clicked.connect(alignment_mirror.apply_to_portable)
        apply_layout.addWidget(apply_to_portable_button, 1)

    stacked_widgets = [camera_control_widget, properties_widget, alignment_widget]

    if apply_widget is not None:
        stacked_widgets.append(apply_widget)

    stacked_widgets.append(alpha_view_ui.control)
    widget = stack_widgets(stacked_widgets)

    # Same side margins and gap as the camera-control button rows so
    # the two buttons line up with the four above (each spans a pair);
    # the bottom margin separates them from the alpha table below, or
    # from the optional Apply to Portable row, which then closes the
    # block instead. The Camera Properties button takes the same side
    # margins.
    # Read only now: Qt's default layout margin is wider for a widget
    # that is still a window than for a child, so it settles once the
    # camera widget sits inside the stack.
    _camera_layout = camera_control_widget.layout()
    _camera_margins = _camera_layout.contentsMargins()
    alignment_bottom_margin = 12

    if apply_widget is not None:
        alignment_bottom_margin = _camera_layout.spacing()
        apply_layout.setContentsMargins(
            _camera_margins.left(), 0, _camera_margins.right(), 12
        )
        apply_layout.setSpacing(_camera_layout.spacing())

    alignment_layout.setContentsMargins(
        _camera_margins.left(), 0, _camera_margins.right(), alignment_bottom_margin
    )
    alignment_layout.setSpacing(_camera_layout.spacing())
    properties_layout.setContentsMargins(
        _camera_margins.left(), 0, _camera_margins.right(), _camera_layout.spacing()
    )

    return CameraControlsSection(
        title="Camera Controls",
        widget=widget,
        camera_control_widget=camera_control_widget,
        camera_properties_window=camera_properties_window,
        camera_properties_button=camera_properties_button,
        alpha_view_ui=alpha_view_ui,
        alignment_mirror=alignment_mirror,
        apply_to_portable_button=apply_to_portable_button,
    )
