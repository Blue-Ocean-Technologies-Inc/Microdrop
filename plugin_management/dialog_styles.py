# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Theme-aware style-sheet helpers for plugin-management dialogs.

Every colour and font resolves through ``microdrop_style`` against the live
application palette so light and dark themes stay readable with no hard-coded
colours or font names.
"""

# Standard library imports.
import itertools

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traitsui.api import CustomEditor, UItem

# Microdrop style imports.
from microdrop_style import colour_roles, panel_theme
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY, TEXT_FONT_FAMILY
from microdrop_style.palette_helpers import css, with_alpha
from microdrop_style.touch_style import touch_glyph_path
from microdrop_style.typography import BODY_TEXT, META, SECTION_TITLE, SUBSECTION_TITLE

_ROLE = QtGui.QPalette.ColorRole
_STYLED_LABEL_IDS = itertools.count(1)

#: Unified Material glyph size (px) across all plugin dialogs.
DESKTOP_GLYPH_PX = 20
TOUCH_GLYPH_PX = 24


def glyph_font(pixel_size=DESKTOP_GLYPH_PX):
    """Return a Material Symbols ``QFont`` sized in pixels."""
    font = QtGui.QFont(ICON_FONT_FAMILY)
    font.setPixelSize(pixel_size)

    return font


def current_palette():
    """Return the active application palette, or a default palette when no
    QApplication exists yet."""
    if QtWidgets.QApplication.instance() is not None:
        return panel_theme.theme_palette()

    return QtGui.QPalette()


def _strip_padding(qss):
    """Remove local padding declarations so application touch QSS governs size."""
    import re

    return re.sub(r"\s*padding\s*:[^;]+;", "", qss)


def primary_button_css(touch=False):
    """Filled brand-green style for the primary action in a dialog or panel."""
    qss = panel_theme.primary_button_style(current_palette())

    return _strip_padding(qss) if touch else qss


def mark_dialog_primary_button(control, text_prefix):
    """Find the footer button in ``control`` whose label starts with
    ``text_prefix`` and tag it as the dialog's primary action so
    ``attach_dialog_touch_theme`` styles and refreshes it."""
    if control is None:
        return None

    for box in control.findChildren(QtWidgets.QDialogButtonBox):
        for btn in box.buttons():
            label = btn.text().replace("&", "").strip()

            if label.startswith(text_prefix):
                btn.setProperty("_plugin_style_role", "primary")
                btn.setStyleSheet(primary_button_css())

                return btn

    return None


def quiet_button_css(touch=False):
    """Subtle outlined style for secondary actions such as Cancel or Later."""
    qss = panel_theme.quiet_button_style(current_palette())

    return _strip_padding(qss) if touch else qss


def outlined_button_css(touch=False):
    """Link-coloured outlined button for recovery actions (Retry, Sign in)."""
    qss = panel_theme.outlined_button_style(current_palette())

    return _strip_padding(qss) if touch else qss


def readable_severity_color(severity):
    """Resolve a semantic severity colour against the live application palette."""
    palette = current_palette()
    raw = panel_theme.role_color(palette, colour_roles.SEVERITY[severity])

    return panel_theme.readable_accent(raw, palette)


def muted_cell_color():
    """Resolve muted table-cell colour against the live application palette."""
    return panel_theme.muted_text(current_palette())


def link_button_css():
    """Inline clickable text button (e.g. 'Use an access token')."""
    palette = current_palette()

    return panel_theme.link_button_style(palette, panel_theme.link_color(palette))


def icon_button_css(pixel_size=DESKTOP_GLYPH_PX):
    """Borderless Material-glyph push button (e.g. Refresh, Copy, Overflow)."""
    return panel_theme.icon_button_style(
        current_palette(), pixel_size=pixel_size, selector="QPushButton"
    )


def _severity_prefix(severity):
    """Embed a CSS comment marker so live theme refresh preserves severity."""
    return f"/* severity:{severity} */ " if severity else ""


def icon_label_css(severity=None, pixel_size=DESKTOP_GLYPH_PX):
    """Non-interactive Material-glyph label in a semantic severity or muted colour."""
    palette = current_palette()

    if severity is None:
        color = panel_theme.muted_text(palette)
    else:
        raw = panel_theme.role_color(palette, colour_roles.SEVERITY[severity])
        color = panel_theme.readable_accent(raw, palette)

    return (
        f"{_severity_prefix(severity)}"
        f"QLabel {{ font-family: '{ICON_FONT_FAMILY}';"
        f" font-size: {pixel_size}px; color: {css(color)}; }}"
    )


def section_title_css():
    """Channel or pane title label style."""
    palette = current_palette()
    text = css(palette.color(_ROLE.Text))

    return (
        f"QLabel {{ font-family: '{TEXT_FONT_FAMILY}';"
        f" font-size: {SECTION_TITLE.points}pt; font-weight: 600;"
        f" color: {text}; }}"
    )


def subsection_title_css():
    """Inline panel heading style."""
    palette = current_palette()
    text = css(palette.color(_ROLE.Text))

    return (
        f"QLabel {{ font-family: '{TEXT_FONT_FAMILY}';"
        f" font-size: {SUBSECTION_TITLE.points}pt; font-weight: 600;"
        f" color: {text}; }}"
    )


def muted_label_css():
    """Secondary/muted metadata text (channel URL, counts, hints)."""
    palette = current_palette()
    muted = css(panel_theme.muted_text(palette))

    return (
        f"QLabel {{ font-family: '{TEXT_FONT_FAMILY}';"
        f" font-size: {META.points}pt; color: {muted}; }}"
    )


def status_label_css(severity=None):
    """Readable status text in a severity colour, or muted when ``severity`` is None."""
    palette = current_palette()

    if severity is None:
        color = panel_theme.muted_text(palette)
    else:
        raw = panel_theme.role_color(palette, colour_roles.SEVERITY[severity])
        color = panel_theme.readable_accent(raw, palette)

    return (
        f"{_severity_prefix(severity)}"
        f"QLabel {{ font-family: '{TEXT_FONT_FAMILY}';"
        f" font-size: {BODY_TEXT.points}pt;"
        f" color: {css(color)}; }}"
    )


def label_css_for_role(role, severity=None, pixel_size=DESKTOP_GLYPH_PX):
    """Return the QSS string for a styled label ``role``."""
    if role == "icon_label":
        return icon_label_css(severity, pixel_size=pixel_size)

    if role == "section_title":
        return section_title_css()

    if role == "subsection_title":
        return subsection_title_css()

    if role == "muted":
        return muted_label_css()

    if role == "status":
        return status_label_css(severity)

    return ""


def _make_styled_label(parent, editor, text, role, severity, pixel_size, tooltip):
    """CustomEditor factory for static styled text and Material glyph labels."""
    label = QtWidgets.QLabel(text)
    label.setProperty("_plugin_style_role", role)

    if severity is not None:
        label.setProperty("_plugin_severity", severity)

    if role == "icon_label":
        font = QtGui.QFont(ICON_FONT_FAMILY)
        font.setPixelSize(pixel_size)
        label.setFont(font)
        label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

    if tooltip:
        label.setToolTip(tooltip)
        label.setAccessibleName(tooltip)

    return label


def styled_label(
    text, role, severity=None, pixel_size=DESKTOP_GLYPH_PX, tooltip="", **item_kwargs
):
    """Return a TraitsUI ``UItem`` rendering static text or a Material glyph
    with ``style_sheet`` applied (unlike ``traitsui.api.Label``, which skips
    ``item.style_sheet`` in TraitsUI Qt)."""
    qss = label_css_for_role(role, severity=severity, pixel_size=pixel_size)
    item_kwargs.setdefault("id", f"styled_label_{next(_STYLED_LABEL_IDS)}")

    return UItem(
        "trait_added",
        editor=CustomEditor(
            _make_styled_label, text, role, severity, pixel_size, tooltip
        ),
        style_sheet=qss,
        **item_kwargs,
    )


def banner_style_sheet(severity=None, selector="QWidget#status_banner"):
    """Subtle card surface scoped to its container so children are untouched."""
    palette = current_palette()
    fill = css(panel_theme.card_fill(palette))

    if severity is not None:
        accent = panel_theme.role_color(palette, colour_roles.SEVERITY[severity])
        border = css(with_alpha(accent, 0.45))
    else:
        border = css(panel_theme.card_border(palette))

    return (
        f"{_severity_prefix(severity)}"
        f"{selector} {{"
        f" background-color: {fill}; border: 1px solid {border};"
        " border-radius: 6px; }"
    )


def table_header_css(touch=False):
    """Palette-aware header styling with the sort indicator at center right."""
    palette = current_palette()
    bg = css(panel_theme.card_fill(palette))
    border = css(panel_theme.card_border(palette))
    text = css(palette.color(_ROLE.Text))
    arrow = panel_theme.muted_text(palette).name()
    up_url = touch_glyph_path("chevron_up", arrow)
    down_url = touch_glyph_path("chevron_down", arrow)
    pad = "8px 26px 8px 8px" if touch else "4px 22px 4px 8px"
    arrow_px = 14 if touch else 12
    inset = 5 if touch else 4

    return (
        "QHeaderView::section {"
        f" padding: {pad};"
        " border: none;"
        f" border-right: 1px solid {border};"
        f" border-bottom: 1px solid {border};"
        f" background-color: {bg};"
        f" color: {text};"
        " }"
        " QHeaderView::up-arrow, QHeaderView::down-arrow {"
        " subcontrol-origin: padding;"
        " subcontrol-position: center right;"
        f" right: {inset}px;"
        f" width: {arrow_px}px;"
        f" height: {arrow_px}px;"
        " }"
        f" QHeaderView::up-arrow {{ image: url({up_url}); }}"
        f" QHeaderView::down-arrow {{ image: url({down_url}); }}"
    )


def html_theme_css():
    """Theme-aware CSS for ``HTMLEditor`` panes derived from the live palette."""
    palette = current_palette()
    text = css(palette.color(_ROLE.Text))
    bg = css(palette.color(_ROLE.Base))
    muted = css(panel_theme.muted_text(palette))
    link = css(panel_theme.readable_accent(panel_theme.link_color(palette), palette))
    warn = css(
        panel_theme.readable_accent(
            panel_theme.role_color(palette, colour_roles.SEVERITY["warning"]), palette
        )
    )

    return (
        f"body {{ font-family: '{TEXT_FONT_FAMILY}', sans-serif;"
        f" font-size: {BODY_TEXT.points}pt; margin: 10px;"
        f" color: {text}; background-color: {bg}; }}"
        f" h2 {{ font-size: {SECTION_TITLE.points}pt; font-weight: 600;"
        " margin: 0 0 4px; word-break: break-word; }"
        f" h3 {{ font-size: {SUBSECTION_TITLE.points}pt; font-weight: 600;"
        " margin: 12px 0 4px; }"
        f" .meta {{ color: {muted}; font-size: {META.points}pt; margin: 0 0 10px; }}"
        f" .status {{ color: {muted}; font-size: {META.points}pt; margin: 0 0 8px; }}"
        f" .notice {{ color: {warn}; margin: 6px 0; }}"
        " table { border-collapse: collapse; width: 100%; }"
        f" th {{ text-align: left; vertical-align: top; padding: 3px 12px 3px 0;"
        f" font-weight: 600; white-space: nowrap; color: {muted}; }}"
        " td { vertical-align: top; padding: 3px 0; word-break: break-word; }"
        " td.mono { font-family: Consolas, 'Courier New', monospace; font-size: 9pt; }"
        f" a {{ color: {link}; text-decoration: none; }}"
        " a:hover { text-decoration: underline; }"
        " ul.deps { margin: 4px 0; padding-left: 18px; }"
    )
