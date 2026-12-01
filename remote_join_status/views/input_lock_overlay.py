# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portable's input-lock overlay: the joined computer is in control.

While the input lock exists, a faint tint and an amber frame mark the main
window, and the Unlock card sits at its bottom edge, so the window stays
visible. An application event filter drops the local user's input — mouse, wheel,
touch, tablet, keys and shortcuts — aimed at the main window or its
floating panes. Nothing else is touched: repaints, timers, Redis and
Dramatiq messages, and every programmatic change still reach the widgets,
so the window keeps mirroring what the joined computer does. Dialogs of
their own stay usable.

The card carries an Unlock button that must be held for the injected hold
time (``UNLOCK_HOLD_S`` by default), read afresh at each press; completing
the hold calls the injected ``on_unlock``. Its minimize button hides just
the card: the tint, frame and input blocking stay. A tap on the restore
widget (the status-bar icon) brings the card back, or a tap anywhere on the
window when there is none. A new lock always starts with the card shown.
Raw Qt: TraitsUI has no overlay or press-and-hold widget.

Runs standalone against just the model and a window::

    window = QtWidgets.QMainWindow()
    presenter = InputLockOverlayPresenter(
        model=RemoteJoinStatus(), window=window, on_unlock=print
    )
"""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traits.api import Any, Callable, HasTraits, Instance, observe

# Microdrop style imports.
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY

# Local imports.
from ..consts import (
    LOCK_CARD_MAX_WINDOW_FRACTION,
    LOCK_CARD_MIN_WIDTH_PX,
    LOCK_CARD_MINIMIZE_BUTTON_PX,
    LOCK_CARD_MINIMIZE_GLYPH,
    LOCK_CARD_MINIMIZE_GLYPH_PX,
    LOCK_CARD_TITLE_FONT_SCALE,
    OVERLAY_FRAME_PX,
    OVERLAY_FRAME_RGBA,
    OVERLAY_SHADE_RGBA,
    UNLOCK_BUTTON_GLYPH,
    UNLOCK_BUTTON_GLYPH_PX,
    UNLOCK_BUTTON_MIN_HEIGHT_PX,
    UNLOCK_HOLD_S,
    UNLOCK_PROGRESS_INTERVAL_MS,
)
from ..models.remote_join_status import RemoteJoinStatus

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

_EVENT = QtCore.QEvent.Type

#: The events a user's own input arrives as.
USER_INPUT_EVENTS = frozenset(
    {
        _EVENT.MouseButtonPress,
        _EVENT.MouseButtonRelease,
        _EVENT.MouseButtonDblClick,
        _EVENT.MouseMove,
        _EVENT.Wheel,
        _EVENT.ContextMenu,
        _EVENT.KeyPress,
        _EVENT.KeyRelease,
        _EVENT.ShortcutOverride,
        _EVENT.TouchBegin,
        _EVENT.TouchUpdate,
        _EVENT.TouchEnd,
        _EVENT.TabletPress,
        _EVENT.TabletRelease,
        _EVENT.TabletMove,
        _EVENT.NativeGesture,
        _EVENT.Gesture,
    }
)

#: The events that start a press, which bring back a minimized card.
PRESS_EVENTS = frozenset(
    {_EVENT.MouseButtonPress, _EVENT.TouchBegin, _EVENT.TabletPress}
)

#: Hold progress resolution.
_PROGRESS_STEPS = 1000


def _title_font(font):
    """Return a bold copy of ``font``, ``LOCK_CARD_TITLE_FONT_SCALE`` times
    larger."""
    font = QtGui.QFont(font)
    font.setBold(True)

    # A font sized in pixels reports -1 points.
    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * LOCK_CARD_TITLE_FONT_SCALE)

    else:
        font.setPixelSize(round(font.pixelSize() * LOCK_CARD_TITLE_FONT_SCALE))

    return font


class InputLockOverlay(QtWidgets.QWidget):
    """A shade over ``window`` that keeps the local user's input out of it."""

    def __init__(self, window, on_unlock, read_hold_s):
        super().__init__(window)
        self._window = window
        self._on_unlock = on_unlock
        self._read_hold_s = read_hold_s
        self._hold_s = read_hold_s()
        self._restore_widget = None
        self._minimized = False
        self._filtering = False

        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

        self._message = QtWidgets.QLabel()
        self._message.setWordWrap(True)
        self._message.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._message.setFont(_title_font(self._message.font()))

        minimize_font = QtGui.QFont(ICON_FONT_FAMILY)
        minimize_font.setPixelSize(LOCK_CARD_MINIMIZE_GLYPH_PX)

        minimize_hint = "Hide this card; tap the status-bar icon to show it again"
        self._minimize_button = QtWidgets.QToolButton()
        self._minimize_button.setText(LOCK_CARD_MINIMIZE_GLYPH)
        self._minimize_button.setFont(minimize_font)
        self._minimize_button.setAutoRaise(True)
        self._minimize_button.setFixedSize(
            LOCK_CARD_MINIMIZE_BUTTON_PX, LOCK_CARD_MINIMIZE_BUTTON_PX
        )
        self._minimize_button.setToolTip(minimize_hint)
        self._minimize_button.setAccessibleName(minimize_hint)
        self._minimize_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._minimize_button.clicked.connect(self._minimize_card)

        glyph_font = QtGui.QFont(ICON_FONT_FAMILY)
        glyph_font.setPixelSize(UNLOCK_BUTTON_GLYPH_PX)

        self._button = QtWidgets.QPushButton(UNLOCK_BUTTON_GLYPH)
        self._button.setFont(glyph_font)
        self._button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._button.setMinimumHeight(UNLOCK_BUTTON_MIN_HEIGHT_PX)
        self._button.pressed.connect(self._start_hold)
        self._button.released.connect(self._cancel_hold)

        self._progress = QtWidgets.QProgressBar()
        self._progress.setRange(0, _PROGRESS_STEPS)
        self._progress.setTextVisible(False)

        self._held = QtCore.QElapsedTimer()
        self._hold_timer = QtCore.QTimer(self)
        self._hold_timer.setInterval(UNLOCK_PROGRESS_INTERVAL_MS)
        self._hold_timer.timeout.connect(self._advance_hold)

        # The progress bar sits above the button: a hand holding the button
        # would cover a bar below it.
        self._card = QtWidgets.QFrame()
        self._card.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self._card.setAutoFillBackground(True)
        card_layout = QtWidgets.QVBoxLayout(self._card)
        card_layout.setContentsMargins(24, 20, 24, 20)
        card_layout.setSpacing(14)

        # The spacing left of the title matches the minimize button on its
        # right, so the title stays centred on the card.
        self._header = QtWidgets.QHBoxLayout()
        self._header.setSpacing(card_layout.spacing())
        self._header.addSpacing(LOCK_CARD_MINIMIZE_BUTTON_PX)
        self._header.addWidget(self._message, 1)
        self._header.addWidget(
            self._minimize_button, 0, QtCore.Qt.AlignmentFlag.AlignTop
        )

        card_layout.addLayout(self._header)
        card_layout.addWidget(self._progress)
        card_layout.addWidget(self._button)

        # The card sits at the bottom edge so it covers as little as possible.
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 24)
        layout.addStretch()
        layout.addWidget(
            self._card,
            0,
            QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignBottom,
        )

        self.hide()

    # --- Public interface ----------------------------------------------------

    def set_message(self, text):
        """Say who controls the portable."""
        self._message.setText(text)
        self._fit_card()

    def set_restore_widget(self, widget):
        """Let a tap on ``widget`` bring back the minimized card; None lets a
        tap anywhere on the window do it."""
        self._restore_widget = widget

    def show_over_window(self):
        """Cover the window and start keeping input out of it."""
        self._show_hold_hint(self._read_hold_s())
        self.setGeometry(self._window.rect())
        self.show()
        self.raise_()

        if not self._filtering:
            QtWidgets.QApplication.instance().installEventFilter(self)
            self._filtering = True

    def hide_from_window(self):
        """Uncover the window and let input through again; the next lock
        starts with the card shown."""
        self._cancel_hold()
        self.hide()

        self._minimized = False
        self._card.show()

        if self._filtering:
            QtWidgets.QApplication.instance().removeEventFilter(self)
            self._filtering = False

    # --- Qt overrides --------------------------------------------------------

    def eventFilter(self, watched, event):
        """Follow the window's size and stacking; drop user input aimed at
        the window or its floating panes, except at this overlay. While the
        card is minimized, a press on the restore widget brings it back."""
        kind = event.type()

        if watched is self._window:
            if kind == _EVENT.Resize:
                self.setGeometry(self._window.rect())

            elif kind == _EVENT.ChildAdded:
                self.raise_()

        if kind not in USER_INPUT_EVENTS:
            return False

        # A QWindow passes input on to its widgets, the overlay's own among
        # them: only widget deliveries are judged.
        if not isinstance(watched, QtWidgets.QWidget):
            return False

        # The shade covers the status bar too, so the press usually lands
        # on this overlay rather than on the icon: judged by position.
        if (
            self._minimized
            and kind in PRESS_EVENTS
            and self._presses_restore_target(watched, event)
        ):
            self._restore_card()
            event.accept()

            return True

        if watched is self or self.isAncestorOf(watched):
            return False

        if not self._belongs_to_window(watched):
            return False

        # Accepted, a ShortcutOverride also keeps the key from firing a
        # shortcut.
        event.accept()

        return True

    def event(self, event):
        """Swallow input landing on the shade itself, so it does not
        propagate to the window underneath."""

        if event.type() in USER_INPUT_EVENTS:
            event.accept()

            return True

        return super().event(event)

    def paintEvent(self, event):
        """Tint and frame the window."""
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor(*OVERLAY_SHADE_RGBA))

        painter.setPen(QtGui.QPen(QtGui.QColor(*OVERLAY_FRAME_RGBA), OVERLAY_FRAME_PX))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)

        half = OVERLAY_FRAME_PX // 2
        painter.drawRect(self.rect().adjusted(half, half, -half, -half))

    def resizeEvent(self, event):
        """Re-fit the card to the window's new size."""
        super().resizeEvent(event)
        self._fit_card()

    # --- Protected interface -------------------------------------------------

    def _fit_card(self):
        """Widen the card to fit the title on one line where the window has
        room, else wrap it, and give it the height its layout needs at that
        width."""
        margins = self._card.layout().contentsMargins()
        padding = margins.left() + margins.right() + 2 * self._card.frameWidth()

        # The minimize button and its mirror spacing flank the title.
        padding += 2 * (LOCK_CARD_MINIMIZE_BUTTON_PX + self._header.spacing())

        title_width = self._message.fontMetrics().horizontalAdvance(
            self._message.text()
        )

        widest = int(self.width() * LOCK_CARD_MAX_WINDOW_FRACTION)
        width = max(LOCK_CARD_MIN_WIDTH_PX, title_width + padding)

        # A window narrower than the card's minimum still gets the minimum.
        width = min(width, max(widest, LOCK_CARD_MIN_WIDTH_PX))

        # Fixed, as the shade's centring layout would squeeze a card whose
        # height depends on its width down to its minimum.
        self._card.setFixedSize(width, self._card.heightForWidth(width))
        self._card.updateGeometry()

    def _belongs_to_window(self, widget):
        top = widget.window()

        if top is self._window:
            return True

        return (
            isinstance(top, QtWidgets.QDockWidget)
            and top.parentWidget() is self._window
        )

    def _presses_restore_target(self, watched, event):
        """Return True when ``event`` presses the restore widget, or, with
        none showing, anywhere on the window."""
        target = self._showing_restore_widget()

        if target is None:
            return watched is self or self._belongs_to_window(watched)

        points = event.points()

        if not points:
            return False

        position = points[0].globalPosition().toPoint()

        return target.rect().contains(target.mapFromGlobal(position))

    def _showing_restore_widget(self):
        """Return the restore widget while it shows, else None."""

        if self._restore_widget is None:
            return None

        # At app exit the window may already have deleted the widget.
        try:
            showing = self._restore_widget.isVisible()

        except RuntimeError:
            return None

        return self._restore_widget if showing else None

    def _minimize_card(self):
        """Hide the card only; the window stays locked."""
        self._cancel_hold()
        self._card.hide()
        self._minimized = True

        logger.info("Input lock card minimized; a tap on the status icon restores it")

    def _restore_card(self):
        self._minimized = False
        self._card.show()

        logger.info("Input lock card restored")

    def _show_hold_hint(self, hold_s):
        hint = f"Hold to unlock ({hold_s} s)"
        self._button.setToolTip(hint)
        self._button.setAccessibleName(hint)

    def _start_hold(self):
        # Read at each press, so a changed preference applies at once.
        self._hold_s = self._read_hold_s()
        self._show_hold_hint(self._hold_s)

        self._held.start()
        self._progress.setValue(0)
        self._hold_timer.start()

    def _cancel_hold(self):
        self._hold_timer.stop()
        self._progress.setValue(0)

    def _advance_hold(self):
        fraction = self._held.elapsed() / (self._hold_s * 1000)
        self._progress.setValue(min(_PROGRESS_STEPS, int(fraction * _PROGRESS_STEPS)))

        if fraction < 1:
            return

        self._cancel_hold()
        self._on_unlock()


class InputLockOverlayPresenter(HasTraits):
    """Show the overlay over ``window`` while the model's inputs are locked."""

    #: The remote-join state; its ``inputs_locked`` drives the overlay.
    model = Instance(RemoteJoinStatus)

    #: The main window's QMainWindow; None until it exists.
    window = Any()

    #: Called once the Unlock button was held long enough.
    on_unlock = Callable()

    #: Returns how long (s) Unlock must be held; called at each press.
    read_unlock_hold_s = Callable(lambda: UNLOCK_HOLD_S)

    #: The widget whose tap brings back the minimized card (the status-bar
    #: icon); None lets a tap anywhere on the window do it.
    restore_widget = Any()

    #: The overlay, made the first time the inputs are locked.
    _overlay = Any()

    @observe(["model:inputs_locked", "model:lock_message", "window"], dispatch="ui")
    def _sync_overlay(self, event):
        self.sync()

    def sync(self):
        """Show or hide the overlay to match the model."""

        if self.window is None or self.model is None:
            return

        if not self.model.inputs_locked:
            if self._overlay is not None:
                if self._overlay.isVisible():
                    logger.info("Input lock overlay cleared")

                self._overlay.hide_from_window()

            return

        if self._overlay is None:
            self._overlay = InputLockOverlay(
                self.window, self._unlock, self.read_unlock_hold_s
            )

        if not self._overlay.isVisible():
            logger.info(f"Input lock overlay shown: locked by {self.model.lock.host}")

        self._overlay.set_restore_widget(self.restore_widget)
        self._overlay.set_message(self.model.lock_message)
        self._overlay.show_over_window()

    def dispose(self):
        """Take the overlay off the window for good."""

        if self._overlay is None:
            return

        # At app exit the window may already have deleted the overlay.
        try:
            self._overlay.hide_from_window()
            self._overlay.deleteLater()

        except RuntimeError as e:
            logger.debug(f"Input-lock overlay already deleted: {e}")

        self._overlay = None

    def _unlock(self):
        logger.info(
            f"Input lock overridden here by holding Unlock (was locked by "
            f"{self.model.lock.host})"
        )
        self.on_unlock()
