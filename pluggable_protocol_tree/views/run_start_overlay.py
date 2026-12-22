# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The screen over the tree before a run's first step: the warm-up countdown
and, when the protocol has a start message, that message with an OK button the
end of the warm-up enables."""

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets

# Microdrop style imports.
from microdrop_style.panel_theme import primary_button_style, theme_palette

# Microdrop utils imports.
from microdrop_utils.pyside_helpers import LoadingOverlay

#: Widest the message grows, and the space kept around it, px.
MESSAGE_MAX_WIDTH = 460
MESSAGE_MARGIN = 24

#: Height the rest of the screen needs beside a long message, px: during the
#: countdown, and once only the heading and the OK are left.
COUNTDOWN_CHROME_HEIGHT = 190
READY_CHROME_HEIGHT = 120

#: Least height a long message scrolls in, px.
MESSAGE_MIN_HEIGHT = 40

OK_WAITING_TOOLTIP = "Available once the warm-up is over"
OK_READY_TOOLTIP = "Start the protocol"

# The overlay is dark in either theme, so the card's colours are its own.
MESSAGE_CARD_STYLE = (
    "QScrollArea { background: rgba(255, 255, 255, 28);"
    " border: 1px solid rgba(255, 255, 255, 70); border-radius: 6px; }"
    " QScrollArea > QWidget > QWidget { background: transparent; }"
)
MESSAGE_TEXT_STYLE = "font-size: 16px; color: white; background: transparent;"
OK_DISABLED_STYLE = (
    " QPushButton:disabled { background: rgba(255, 255, 255, 40);"
    " color: rgba(255, 255, 255, 120); }"
)


class RunStartOverlay(LoadingOverlay):
    """Warm-up countdown over the tree, with the protocol's start message."""

    #: The operator pressed OK on the start message.
    acknowledged = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.layout.setSpacing(12)

        # Plain text: the operator's own words, never markup.
        self.lbl_start_message = QtWidgets.QLabel()
        self.lbl_start_message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.lbl_start_message.setWordWrap(True)
        self.lbl_start_message.setMargin(12)
        self.lbl_start_message.setStyleSheet(MESSAGE_TEXT_STYLE)

        self.message_card = QtWidgets.QScrollArea()
        self.message_card.setWidget(self.lbl_start_message)
        self.message_card.setWidgetResizable(True)
        self.message_card.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.message_card.setStyleSheet(MESSAGE_CARD_STYLE)

        self.btn_ok = QtWidgets.QPushButton("OK")
        self.btn_ok.setFixedSize(120, 34)
        self.btn_ok.setStyleSheet(
            primary_button_style(theme_palette()) + OK_DISABLED_STYLE
        )
        self.btn_ok.clicked.connect(self._on_ok)

        centered = QtCore.Qt.AlignmentFlag.AlignHCenter
        self.layout.insertWidget(1, self.message_card, 0, centered)
        self.layout.setAlignment(self.progress_bar, centered)
        self.layout.addWidget(self.btn_ok, 0, centered)

        # Keep the rows together in the middle, whatever the tree's height.
        self.layout.insertStretch(0, 1)
        self.layout.addStretch(1)

        self._show_message("")
        parent.installEventFilter(self)

    def show_run_start(self, heading, warmup_ms, start_message=""):
        """Cover the tree for a warm-up of ``warmup_ms``, with
        ``start_message`` (if any) and its OK greyed out."""
        self.btn_ok.setEnabled(False)
        self.btn_ok.setToolTip(OK_WAITING_TOOLTIP)
        self._show_message(start_message)
        self.show_loading(heading, duration_ms=warmup_ms, auto_stop=False)

    def allow_acknowledgement(self, heading="Ready to start"):
        """The warm-up is over: the OK now starts the run."""
        self.update_timer.stop()
        self._total_duration_ms = 0
        self.progress_bar.hide()
        self.lbl_timer.hide()
        self.lbl_message.setText(heading)

        self.btn_ok.setEnabled(True)
        self.btn_ok.setToolTip(OK_READY_TOOLTIP)
        self._fit_message()

    def eventFilter(self, watched, event):
        # The message can wait for minutes, so follow the tree's size.
        if event.type() == QtCore.QEvent.Type.Resize and self.isVisible():
            self.resize(event.size())
            self._fit_message()

        return super().eventFilter(watched, event)

    def _show_message(self, text):
        self.lbl_start_message.setText(text)
        self.message_card.setVisible(bool(text))
        self.btn_ok.setVisible(bool(text))
        self._fit_message()

    def _fit_message(self):
        """Size the card to its text, scrolling what the tree is too low for."""
        available = self.parent().size()
        width = min(MESSAGE_MAX_WIDTH, available.width() - 2 * MESSAGE_MARGIN)
        frame = 2 * self.message_card.frameWidth()
        text_height = self.lbl_start_message.heightForWidth(width - frame) + frame
        chrome = (
            READY_CHROME_HEIGHT if self.btn_ok.isEnabled() else COUNTDOWN_CHROME_HEIGHT
        )
        room = max(MESSAGE_MIN_HEIGHT, available.height() - chrome)

        self.message_card.setFixedSize(max(width, 1), max(min(text_height, room), 1))

    def _on_ok(self):
        # Once only: the run is released by the first press.
        self.btn_ok.setEnabled(False)
        self.acknowledged.emit()
