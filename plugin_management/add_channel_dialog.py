# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Add Plugin Channel dialog: Owner + Channel fields on prefix.dev by default,
one-glyph switch to full URL entry, unified paste, live validation, and
'Open existing channel' for duplicates."""

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets
from traits.api import Any, Bool
from traitsui.api import (
    Action,
    ButtonEditor,
    Handler,
    HGroup,
    TextEditor,
    UItem,
    VGroup,
    View,
    spring,
)

# Microdrop package imports.
from microdrop_application.helpers import is_touch_mode

# Microdrop style imports.
from microdrop_style.icons.icons import (
    ICON_CHECK_CIRCLE,
    ICON_ERROR,
    ICON_PASTE,
    ICON_WARNING,
)

# Local imports.
from .add_channel_qt_helpers import (
    CHANNEL_PLACEHOLDER,
    OWNER_PLACEHOLDER,
    AddChannelEventFilter,
    configure_names_row,
    configure_validation_area,
    sync_error_borders,
    sync_mode_button,
    sync_tab_order,
    tag_add_channel_widgets,
    visible_field_edit,
)
from .channel_url_entry import ENTER_URL_MODE_LABEL
from .consts import CHANNEL_URL_EXAMPLE, CHANNEL_URL_TOOLTIP
from .dialog_styles import (
    icon_button_css,
    mark_dialog_primary_button,
    muted_label_css,
    outlined_button_css,
    status_label_css,
    styled_label,
)
from .dialog_touch_theme import attach_dialog_touch_theme

_PASTE_TOOLTIP = "Paste channel name or URL"
_PUBLIC_HINT_TEXT = "Leave Owner blank for a public channel."
_STACK_WIDTH_THRESHOLD_PX = 420


class AddChannelHandler(Handler):
    """Wires focus, tab order, Owner paste, error borders, and touch stacking."""

    #: True in touch mode or when dialog width is too narrow for inline slashes.
    stacked_layout = Bool(False)

    _touch_theme_filter = Any()
    _event_filter = Any()
    _control = Any()
    _info = Any()

    def init(self, info):
        control = getattr(info.ui, "control", None)
        self._control = control
        self._info = info
        mark_dialog_primary_button(control, "Add")
        tag_add_channel_widgets(control)
        configure_names_row(control)
        self._event_filter = AddChannelEventFilter(self, info, control)

        if control is not None:
            control.installEventFilter(self._event_filter)

            for edit in control.findChildren(QtWidgets.QLineEdit):
                edit.installEventFilter(self._event_filter)

        self._touch_theme_filter = attach_dialog_touch_theme(
            control, on_refresh=self._on_touch_or_palette_refresh
        )
        configure_validation_area(control, touch=is_touch_mode())
        self._sync_layout_mode()
        sync_mode_button(control, info.object)
        sync_error_borders(control, info.object)
        sync_tab_order(control, info.object)
        self._focus_active_field(info.object)

        return True

    def closed(self, info, is_ok):
        if self._touch_theme_filter is not None:
            self._touch_theme_filter.detach()
            self._touch_theme_filter = None

        self._event_filter = None
        self._control = None
        self._info = None

    def _on_touch_or_palette_refresh(self, touch):
        if self._control is None or self._info is None:
            return

        configure_validation_area(self._control, touch=touch)
        self._sync_layout_mode(touch=touch)
        sync_mode_button(self._control, self._info.object)
        sync_error_borders(self._control, self._info.object)

    def _sync_layout_mode(self, touch=None):
        if self._control is None:
            return

        touch_on = is_touch_mode() if touch is None else touch
        width = self._control.width()
        narrow = width > 0 and width < _STACK_WIDTH_THRESHOLD_PX
        stacked = bool(touch_on or narrow)

        if self.stacked_layout != stacked:
            self.stacked_layout = stacked

            if self._info is not None:
                QtCore.QTimer.singleShot(
                    0, lambda: sync_tab_order(self._control, self._info.object)
                )

    def _focus_field(self, field_name):
        edit = visible_field_edit(self._control, field_name)

        if edit is not None:
            edit.setFocus()

    def _focus_active_field(self, entry):
        target = "owner" if entry.is_names_mode else "url"
        QtCore.QTimer.singleShot(0, lambda: self._focus_field(target))

    def object_mode_changed(self, info):
        sync_mode_button(self._control, info.object)
        sync_error_borders(self._control, info.object)
        QtCore.QTimer.singleShot(0, lambda: sync_tab_order(self._control, info.object))
        self._focus_active_field(info.object)

    def object_owner_invalid_changed(self, info):
        sync_error_borders(self._control, info.object)

    def object_channel_invalid_changed(self, info):
        sync_error_borders(self._control, info.object)

    def object_url_invalid_changed(self, info):
        sync_error_borders(self._control, info.object)

    def object_paste_url_changed(self, info):
        clipboard = QtWidgets.QApplication.clipboard()

        if clipboard is not None:
            text = clipboard.text()

            if text.strip():
                info.object.apply_paste(text)

    def object_open_existing_changed(self, info):
        info.object.open_existing_requested = True
        info.ui.result = False
        info.ui.dispose()

    def do_add(self, info):
        if not info.object.attempt_submit():
            return

        info.ui.result = True
        info.ui.dispose()

    def do_cancel(self, info):
        info.ui.result = False
        info.ui.dispose()


def _heading_group():
    return HGroup(
        styled_label(
            "Channel",
            "subsection_title",
            visible_when="is_names_mode and not handler.stacked_layout",
        ),
        styled_label(
            "Channel · prefix.dev",
            "subsection_title",
            visible_when="is_names_mode and handler.stacked_layout",
        ),
        styled_label("Channel URL", "subsection_title", visible_when="is_url_mode"),
        spring,
        UItem(
            "paste_url",
            editor=ButtonEditor(label=ICON_PASTE),
            style_sheet=icon_button_css(20),
            tooltip=_PASTE_TOOLTIP,
        ),
        UItem(
            "toggle_mode",
            editor=ButtonEditor(label_value="mode_toggle_glyph"),
            style_sheet=icon_button_css(20),
            tooltip=ENTER_URL_MODE_LABEL,
        ),
    )


def _names_inputs_group():
    wide_row = HGroup(
        VGroup(
            styled_label(" ", "muted"),
            styled_label("prefix.dev /", "muted"),
        ),
        VGroup(
            styled_label("Owner (optional)", "muted"),
            UItem(
                "owner",
                editor=TextEditor(auto_set=True, placeholder=OWNER_PLACEHOLDER),
            ),
        ),
        VGroup(
            styled_label(" ", "muted"),
            styled_label("/", "muted"),
        ),
        VGroup(
            styled_label("Channel", "muted"),
            UItem(
                "channel_name",
                editor=TextEditor(auto_set=True, placeholder=CHANNEL_PLACEHOLDER),
            ),
        ),
        visible_when="is_names_mode and not handler.stacked_layout",
    )

    stacked_fields = VGroup(
        styled_label("Owner (optional)", "muted"),
        UItem(
            "owner",
            editor=TextEditor(auto_set=True, placeholder=OWNER_PLACEHOLDER),
        ),
        styled_label("Channel", "muted"),
        UItem(
            "channel_name",
            editor=TextEditor(auto_set=True, placeholder=CHANNEL_PLACEHOLDER),
        ),
        visible_when="is_names_mode and handler.stacked_layout",
    )

    return VGroup(wide_row, stacked_fields)


def _validation_group():
    return VGroup(
        VGroup(
            HGroup(
                styled_label(ICON_CHECK_CIRCLE, "icon_label", severity="success"),
                UItem(
                    "validation_message",
                    style="readonly",
                    style_sheet=status_label_css("success"),
                ),
                spring,
            ),
            UItem(
                "normalized_url",
                style="readonly",
                style_sheet=muted_label_css(),
            ),
            visible_when="is_valid and not mode_switch_message",
        ),
        VGroup(
            HGroup(
                styled_label(ICON_WARNING, "icon_label", severity="warning"),
                UItem(
                    "validation_message",
                    style="readonly",
                    style_sheet=status_label_css("warning"),
                ),
                spring,
            ),
            UItem(
                "normalized_url",
                style="readonly",
                style_sheet=muted_label_css(),
            ),
            HGroup(
                UItem("open_existing", style_sheet=outlined_button_css()),
                spring,
            ),
            visible_when="is_duplicate",
        ),
        VGroup(
            HGroup(
                styled_label(ICON_WARNING, "icon_label", severity="warning"),
                UItem(
                    "mode_switch_message",
                    style="readonly",
                    style_sheet=status_label_css("warning"),
                ),
                spring,
            ),
            UItem(
                "normalized_url",
                style="readonly",
                style_sheet=muted_label_css(),
                visible_when="bool(normalized_url)",
            ),
            visible_when="bool(mode_switch_message)",
        ),
        HGroup(
            styled_label(ICON_ERROR, "icon_label", severity="error"),
            UItem(
                "validation_message",
                style="readonly",
                style_sheet=status_label_css("error"),
            ),
            spring,
            visible_when="is_error and not mode_switch_message",
        ),
        spring,
        id="validation_area",
    )


def make_add_channel_view():
    """Build the Add Plugin Channel dialog View (a ``ChannelUrlEntry``)."""
    cancel_action = Action(name="Cancel", action="do_cancel")
    add_action = Action(
        name="Add",
        action="do_add",
        enabled_when="object.is_valid",
    )

    return View(
        VGroup(
            _heading_group(),
            _names_inputs_group(),
            UItem(
                "url",
                editor=TextEditor(auto_set=True, placeholder=CHANNEL_URL_EXAMPLE),
                tooltip=CHANNEL_URL_TOOLTIP,
                visible_when="is_url_mode",
            ),
            _validation_group(),
            styled_label(_PUBLIC_HINT_TEXT, "muted"),
        ),
        handler=AddChannelHandler(),
        buttons=[cancel_action, add_action],
        title="Add Plugin Channel",
        kind="livemodal",
        width=520,
        resizable=True,
    )


#: The Add Channel dialog (a ChannelUrlEntry).
add_channel_view = make_add_channel_view()
