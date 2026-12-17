# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Translucent drop-zone and loading-progress overlay for ``ProtocolTreePane``."""

# Standard library imports.
import math
from pathlib import Path

# Enthought library imports.
from pyface.qt.QtCore import QRectF, Qt, QTimer
from pyface.qt.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette, QPen
from pyface.qt.QtWidgets import QWidget

# Microdrop style imports.
from microdrop_style.colors import GREY, PRIMARY_SHADE, WHITE
from microdrop_style.icons.icons import ICON_FOLDER_OPEN
from microdrop_style.palette_helpers import icon_font, is_dark, rounded_path, with_alpha

#: Indeterminate loading bar animation tick (ms) and phase step per tick.
_ANIM_TICK_MS = 33
_ANIM_PHASE_STEP = 0.035

#: Overlay modes.
_MODE_DROP = "drop"
_MODE_LOADING = "loading"

#: Overlay layout geometry (px).
_FRAME_MARGIN = 12
_FRAME_RADIUS = 12
_CARD_MAX_WIDTH = 340
_CARD_MIN_WIDTH = 200
_CARD_DROP_HEIGHT = 128
_CARD_LOADING_HEIGHT = 144
_CARD_RADIUS = 14
_ICON_BADGE_DIAMETER = 46
_ICON_PIXEL_SIZE = 24
_PROGRESS_BAR_HEIGHT = 4


class ProtocolDropOverlay(QWidget):
    """Translucent overlay drawn over ``ProtocolTreePane`` for file drag-hover
    and protocol-loading progress.

    Transparent for mouse/drag events so showing it never triggers a
    ``DragLeave`` on the underlying pane or tree viewport.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self._filename = ""
        self._mode = _MODE_DROP
        self._status_text = "Drop to Open Protocol"
        self._progress_phase = 0.0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(_ANIM_TICK_MS)
        self._anim_timer.timeout.connect(self._advance_progress)

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()

    @property
    def filename(self) -> str:
        return self._filename

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def status_text(self) -> str:
        return self._status_text

    def _sync_geometry_and_show(self) -> None:
        parent = self.parentWidget()

        if parent is not None:
            self.setGeometry(parent.rect())

        self.raise_()
        self.show()
        self.update()

    def show_for_path(self, path: str) -> None:
        """Show the hover drop-zone cue for ``path``."""
        self._anim_timer.stop()
        self._mode = _MODE_DROP
        self._status_text = "Drop to Open Protocol"
        self._filename = Path(path).name
        self._sync_geometry_and_show()

    def show_loading(self, path: str, status: str = "Loading Protocol…") -> None:
        """Show the loading-progress cue for ``path`` with an animated bar."""
        self._mode = _MODE_LOADING
        self._status_text = status
        self._filename = Path(path).name if path else ""

        if not self._anim_timer.isActive():
            self._progress_phase = 0.0
            self._anim_timer.start()

        self._sync_geometry_and_show()

    def hideEvent(self, event):
        self._anim_timer.stop()
        super().hideEvent(event)

    def _advance_progress(self) -> None:
        self._progress_phase = (self._progress_phase + _ANIM_PHASE_STEP) % 1.0
        self.update()

    def _paint_progress_bar(self, painter, bar_rect, accent, dark) -> None:
        radius = bar_rect.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(with_alpha(accent, 0.22 if dark else 0.18))
        painter.drawRoundedRect(bar_rect, radius, radius)

        # Smooth cosine ease back and forth across the track.
        bar_w = bar_rect.width()
        pill_w = max(24.0, bar_w * 0.34)
        travel = max(0.0, bar_w - pill_w)
        eased = 0.5 - 0.5 * math.cos(2.0 * math.pi * self._progress_phase)
        pill_rect = QRectF(
            bar_rect.left() + travel * eased,
            bar_rect.top(),
            pill_w,
            bar_rect.height(),
        )
        painter.setBrush(accent)
        painter.drawRoundedRect(pill_rect, radius, radius)

    def paintEvent(self, event):
        rect = self.rect()

        if rect.isEmpty():
            return

        dark = is_dark(self.palette())
        is_loading = self._mode == _MODE_LOADING
        accent = QColor(PRIMARY_SHADE[400] if dark else PRIMARY_SHADE[600])
        scrim = QColor(18, 22, 20, 170) if dark else QColor(246, 248, 247, 205)
        card_fill = QColor(GREY["darker"]) if dark else QColor(WHITE)
        card_fill.setAlpha(242)
        title_color = QColor(WHITE) if dark else QColor(GREY["darkest"])
        subtitle_color = self.palette().color(QPalette.ColorRole.PlaceholderText)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Dimmed backdrop across the pane.
        painter.fillRect(rect, scrim)

        # Inset rounded frame (dashed while hovering, solid subtle while loading).
        frame_rect = rect.adjusted(
            _FRAME_MARGIN, _FRAME_MARGIN, -_FRAME_MARGIN, -_FRAME_MARGIN
        )

        if frame_rect.width() > 24 and frame_rect.height() > 24:
            frame_path = rounded_path(frame_rect, _FRAME_RADIUS)
            painter.fillPath(frame_path, with_alpha(accent, 0.08 if dark else 0.07))

            if is_loading:
                frame_pen = QPen(with_alpha(accent, 0.45), 1.5)
            else:
                frame_pen = QPen(with_alpha(accent, 0.85), 2.0)
                frame_pen.setStyle(Qt.PenStyle.CustomDashLine)
                frame_pen.setDashPattern([6.0, 5.0])
                frame_pen.setCapStyle(Qt.PenCapStyle.RoundCap)

            painter.setPen(frame_pen)
            painter.drawPath(frame_path)

        # Centered callout card.
        avail_w = max(0, frame_rect.width() - 24)
        avail_h = max(0, frame_rect.height() - 24)

        if avail_w < 120 or avail_h < 44:
            painter.end()

            return

        full_card_h = _CARD_LOADING_HEIGHT if is_loading else _CARD_DROP_HEIGHT
        compact = avail_h < full_card_h
        card_w = min(_CARD_MAX_WIDTH, max(_CARD_MIN_WIDTH, avail_w))
        card_w = min(card_w, avail_w)
        card_h = (56 if is_loading else 48) if compact else full_card_h
        card_rect = QRectF(
            rect.center().x() - card_w / 2.0,
            rect.center().y() - card_h / 2.0,
            card_w,
            card_h,
        )
        card_path = rounded_path(card_rect.toRect(), _CARD_RADIUS)
        painter.fillPath(card_path, card_fill)
        painter.setPen(QPen(with_alpha(accent, 0.65), 1.5))
        painter.drawPath(card_path)

        text_margin = 16.0
        text_w = max(20.0, card_rect.width() - 2 * text_margin)

        title_font = QFont(self.font())
        title_font.setPixelSize(15)
        title_font.setWeight(QFont.Weight.DemiBold)

        if compact:
            painter.setFont(title_font)
            painter.setPen(title_color)
            title_box = (
                card_rect.adjusted(text_margin, 6, -text_margin, -16)
                if is_loading
                else card_rect.adjusted(text_margin, 0, -text_margin, 0)
            )
            painter.drawText(title_box, Qt.AlignmentFlag.AlignCenter, self._status_text)

            if is_loading:
                bar_rect = QRectF(
                    card_rect.left() + text_margin,
                    card_rect.bottom() - 12.0,
                    text_w,
                    _PROGRESS_BAR_HEIGHT,
                )
                self._paint_progress_bar(painter, bar_rect, accent, dark)

            painter.end()

            return

        # Circular icon badge at the top of the card.
        badge_x = card_rect.center().x() - _ICON_BADGE_DIAMETER / 2.0
        badge_y = card_rect.top() + 16.0
        badge_rect = QRectF(
            badge_x, badge_y, _ICON_BADGE_DIAMETER, _ICON_BADGE_DIAMETER
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(with_alpha(accent, 0.16 if dark else 0.14))
        painter.drawEllipse(badge_rect)

        painter.setFont(icon_font(_ICON_PIXEL_SIZE))
        painter.setPen(accent)
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, ICON_FOLDER_OPEN)

        # Primary title + elided protocol filename.
        painter.setFont(title_font)
        painter.setPen(title_color)
        title_rect = QRectF(
            card_rect.left() + text_margin,
            badge_rect.bottom() + 10.0,
            text_w,
            22.0,
        )
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, self._status_text)

        if self._filename:
            sub_font = QFont(self.font())
            sub_font.setPixelSize(12)
            painter.setFont(sub_font)
            painter.setPen(subtitle_color)
            elided = QFontMetrics(sub_font).elidedText(
                self._filename,
                Qt.TextElideMode.ElideMiddle,
                int(text_w),
            )
            sub_rect = QRectF(
                card_rect.left() + text_margin,
                title_rect.bottom() + 2.0,
                text_w,
                18.0,
            )
            painter.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, elided)

        if is_loading:
            bar_rect = QRectF(
                card_rect.left() + 24.0,
                card_rect.bottom() - 16.0,
                max(20.0, card_rect.width() - 48.0),
                _PROGRESS_BAR_HEIGHT,
            )
            self._paint_progress_bar(painter, bar_rect, accent, dark)

        painter.end()
