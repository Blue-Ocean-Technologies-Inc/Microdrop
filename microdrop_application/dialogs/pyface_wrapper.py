# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""
Pyface-compatible dialog wrapper using styled BaseMessageDialog.

This module provides Pyface-compatible dialog functions that use the custom
styled BaseMessageDialog system, allowing existing Pyface code to use
the application's modern dialog styling without code changes.

Usage:
    # Replace this:
    from pyface.api import confirm, YES, NO

    # With this:
    from microdrop_application.dialogs.pyface_wrapper import confirm, YES, NO

    # Usage remains identical:
    if confirm(parent, "Continue?", title="Confirm") == YES:
        do_something()

``error`` and ``warning`` are also recorded in the notifications drawer,
quietly; ``information`` and ``success`` when passed ``record=True``. See
dialog_records for the ``record``, ``source`` and ``help_target`` keywords.
"""

# Standard library imports.
import html
import traceback
from typing import Optional, Sequence

# Third-party imports.
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QWidget

# Re-export Pyface constants for compatibility
try:
    from pyface.api import CANCEL, NO, OK, YES, FileDialog

    PYFACE_FILE_OK = OK
except ImportError:
    # Fallback if pyface is not available
    YES = 1
    NO = 0
    OK = 1
    CANCEL = 0
    FileDialog = None
    PYFACE_FILE_OK = OK

# Microdrop package imports.
from notifications.consts import (
    SEVERITY_ERROR,
    SEVERITY_INFO,
    SEVERITY_SUCCESS,
    SEVERITY_WARNING,
)

# Local imports.
from .base_message_dialog import BaseMessageDialog
from .dialog_records import record_from_kwargs
from .message_dialog_types import (
    DisclaimerDialog,
    ErrorAlertDialog,
    InformationDialog,
    SuccessDialog,
    WarningAlertDialog,
)


def format_traceback_detail(exc: BaseException) -> str:
    """Full formatted traceback for a dialog's collapsible ``detail`` slot."""
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


def escape_html_multiline(text: str) -> str:
    """HTML-escape ``text`` for a dialog's HTML body, preserving line
    breaks as ``<br>``."""
    return html.escape(text).replace("\n", "<br>")


def _prepare_dialog(
    dialog_factory,
    parent: Optional[QWidget],
    title: str,
    message: str,
    detail: Optional[str] = None,
    detail_visible_lines: Optional[int] = None,
    informative: Optional[str] = None,
    text_format: Optional[str] = None,
    detail_collapsible: Optional[bool] = True,
    modal: Optional[bool] = True,
    **kwargs,
) -> BaseMessageDialog:
    """
    Helper to create and prepare a dialog with common logic for
    informative text (HTML) and details.
    """
    # Use informative as main message if provided, otherwise use message
    main_message = informative if informative else message
    is_html = (text_format == "auto" and informative is not None) or (
        informative is not None
    )

    # When both informative and detail are provided, disable scrolling for
    # main message so informative stays in non-scrollable area
    # except when its given in kwargs.
    disable_main_scrolling = kwargs.pop(
        "disable_main_scrolling",
        informative is not None and detail is not None,
    )

    # Create the dialog
    dialog = dialog_factory(
        parent=parent,
        title=title,
        message=main_message,
        disable_main_scrolling=disable_main_scrolling,
        **kwargs,
    )

    if not modal:
        dialog.setWindowModality(Qt.NonModal)

    # Set message as HTML if informative was provided
    if is_html:
        dialog.set_message(main_message, is_html=True)

    # Add detail in collapsible section if provided
    if detail:
        dialog.add_details_with_copy(
            detail,
            "Details:",
            collapsible=detail_collapsible,
            visible_lines=detail_visible_lines,
        )

    return dialog


def _with_checkbox(dialog, result):
    """Return ``(result, checked)`` if *dialog* has a checkbox, else *result*."""
    if dialog.checkbox is not None:
        return result, dialog.checkbox.isChecked()
    return result


def _apply_ok_cancel_labels(
    dialog, ok_label: str = "OK", cancel_label: str = "Exit"
) -> None:
    """Rename the affirmative ("OK") and dismiss ("Exit") buttons of a styled
    OK/Cancel dialog.

    A label left at its default, or a button the dialog doesn't have (e.g. no
    "Exit" when ``cancel=False``), is a no-op: ``set_button_text`` ignores
    unknown buttons and preserves each button's role styling across the rename,
    and the dialog's result mapping is keyed on the result code, not the label.
    """
    if ok_label != "OK":
        dialog.set_button_text("OK", ok_label)
    if cancel_label != "Exit":
        dialog.set_button_text("Exit", cancel_label)


def confirm(
    parent: Optional[QWidget] = None,
    message: str = "",
    title: str = "Confirm",
    cancel: bool = False,
    yes_label: str = "Yes",
    no_label: str = "No",
    cancel_label: str = "Cancel",
    detail: Optional[str] = None,
    detail_visible_lines: Optional[int] = None,
    informative: Optional[str] = None,
    text_format: Optional[str] = None,
    on_created=None,
    **kwargs,
):
    """
    Pyface-compatible confirm dialog using styled BaseMessageDialog.

    If *checkbox_text* is provided (via kwargs), a checkbox is added to the
    dialog and the return value becomes a ``(result, checked)`` tuple.
    Otherwise the return value is a plain ``int`` (YES / NO / CANCEL) for
    full backward compatibility.

    ``on_created`` is called with the dialog before it opens, for a caller
    that may have to close it (``close_with_result``).
    """
    # Build buttons for a styled question dialog
    dialog_ref = [None]  # Use list for mutable closure reference

    def close_result(result):
        if dialog_ref[0] is not None:
            dialog_ref[0].close_with_result(result)

    buttons = {}

    buttons[yes_label] = {"action": lambda: close_result(BaseMessageDialog.RESULT_YES)}

    if cancel:
        buttons[cancel_label] = {
            "action": lambda: close_result(BaseMessageDialog.RESULT_CANCEL),
            "role": "exit",
        }

    if no_label:
        buttons[no_label] = {
            "action": lambda: close_result(BaseMessageDialog.RESULT_NO),
            "role": "exit",
        }

    # Factory function to create BaseMessageDialog
    def create_dialog(**opts):
        return BaseMessageDialog(
            dialog_type=BaseMessageDialog.TYPE_QUESTION, buttons=buttons, **opts
        )

    dialog = _prepare_dialog(
        create_dialog,
        parent,
        title,
        message,
        detail,
        detail_visible_lines,
        informative,
        text_format,
        **kwargs,
    )
    dialog_ref[0] = dialog

    if on_created is not None:
        on_created(dialog)

    # Show dialog and get result
    result = dialog.exec()

    # Map QDialog results to Pyface constants
    if result in (BaseMessageDialog.RESULT_OK, BaseMessageDialog.RESULT_YES):
        mapped = YES
    elif result == BaseMessageDialog.RESULT_NO:
        mapped = NO
    else:
        mapped = CANCEL

    return _with_checkbox(dialog, mapped)


def _map_choice(result: int, choices) -> Optional[str]:
    """Map a dialog result code back to the caller's choice label.

    Choice *i* closes with ``RESULT_CUSTOM_1 + i``. Anything else —
    the Cancel button's RESULT_CANCEL, Escape, the window-close X —
    is "no choice made" and maps to None.
    """
    offset = result - BaseMessageDialog.RESULT_CUSTOM_1
    if 0 <= offset < len(choices):
        return list(choices)[offset]
    return None


def choose(
    parent: Optional[QWidget] = None,
    message: str = "",
    title: str = "Select an Option",
    choices: Sequence[str] = (),
    cancel: bool = True,
    cancel_label: str = "Cancel",
    detail: Optional[str] = None,
    detail_visible_lines: Optional[int] = None,
    informative: Optional[str] = None,
    text_format: Optional[str] = None,
    **kwargs,
):
    """Styled multi-choice question dialog (issue #542).

    Shows one button per entry in *choices* (kept in order, primary
    styling) plus an optional *cancel_label* button (secondary "exit"
    styling, sorted leftmost by the dialog). Returns the clicked choice
    label, or None when no choice was made — the Cancel button, Escape,
    and the window-close X all mean None.

    Reuses BaseMessageDialog's arbitrary ``buttons`` map and the
    RESULT_CUSTOM_* range (choice i closes with RESULT_CUSTOM_1 + i, so
    more than three choices work — the named constants are just the
    first three codes).

    If *checkbox_text* is provided (via kwargs), a checkbox is added and
    the return value becomes a ``(label_or_None, checked)`` tuple, the
    same convention as the other wrapper functions.
    """
    choices = list(choices)
    if not choices:
        raise ValueError("choose() needs at least one choice")
    if len(set(choices)) != len(choices):
        raise ValueError(f"choose() choices must be unique, got {choices}")
    if cancel and cancel_label in choices:
        raise ValueError(f"cancel_label {cancel_label!r} collides with a choice")

    dialog_ref = [None]  # mutable closure reference, as in confirm()

    def close_result(result):
        if dialog_ref[0] is not None:
            dialog_ref[0].close_with_result(result)

    buttons = {}
    if cancel:
        buttons[cancel_label] = {
            "action": lambda: close_result(BaseMessageDialog.RESULT_CANCEL),
            "role": "exit",
        }
    for i, label in enumerate(choices):
        code = BaseMessageDialog.RESULT_CUSTOM_1 + i
        buttons[label] = {"action": lambda code=code: close_result(code)}

    def create_dialog(**opts):
        return BaseMessageDialog(
            dialog_type=BaseMessageDialog.TYPE_QUESTION,
            buttons=buttons,
            **opts,
        )

    dialog = _prepare_dialog(
        create_dialog,
        parent,
        title,
        message,
        detail,
        detail_visible_lines,
        informative,
        text_format,
        **kwargs,
    )
    dialog_ref[0] = dialog

    result = dialog.exec()
    return _with_checkbox(dialog, _map_choice(result, choices))


def information(
    parent: Optional[QWidget] = None,
    message: str = "",
    title: str = "Information",
    cancel: bool = True,
    detail: Optional[str] = None,
    detail_visible_lines: Optional[int] = None,
    informative: Optional[str] = None,
    text_format: Optional[str] = None,
    detail_collapsible: Optional[bool] = True,
    timeout: Optional[int] = 0,
    ok_label: str = "OK",
    cancel_label: str = "Exit",
    **kwargs,
):
    """
    Pyface-compatible information dialog using styled BaseMessageDialog.

    *ok_label* / *cancel_label* rename the affirmative and dismiss buttons
    (the latter only shown when ``cancel=True``).

        If *checkbox_text* is provided (via kwargs), a checkbox is added to the
    dialog and the return value becomes a ``(result, checked)`` tuple.
    Otherwise the return value is a plain ``int`` (YES / NO / CANCEL) for
    full backward compatibility.
    """

    record_from_kwargs(
        kwargs, SEVERITY_INFO, title, message, informative, detail, record=False
    )

    def create_dialog(**opts):
        return InformationDialog(exit=cancel, **opts)

    dialog = _prepare_dialog(
        create_dialog,
        parent,
        title,
        message,
        detail,
        detail_visible_lines,
        informative,
        text_format,
        detail_collapsible,
        **kwargs,
    )
    _apply_ok_cancel_labels(dialog, ok_label, cancel_label)

    if timeout:  # temp message
        dialog.show()
        QTimer.singleShot(timeout, dialog.close)

    else:
        result = dialog.exec()
        mapped = OK if result == BaseMessageDialog.RESULT_OK else CANCEL
        return _with_checkbox(dialog, mapped)


def success(
    parent: Optional[QWidget] = None,
    message: str = "",
    title: str = "Success",
    cancel: bool = False,
    detail: Optional[str] = None,
    detail_visible_lines: Optional[int] = None,
    informative: Optional[str] = None,
    text_format: Optional[str] = None,
    timeout: Optional[int] = 0,
    ok_label: str = "OK",
    cancel_label: str = "Exit",
    **kwargs,
):
    """
    Pyface-compatible success dialog using styled BaseMessageDialog.

    *ok_label* / *cancel_label* rename the affirmative and dismiss buttons
    (the latter only shown when ``cancel=True``).

        If *checkbox_text* is provided (via kwargs), a checkbox is added to the
    dialog and the return value becomes a ``(result, checked)`` tuple.
    Otherwise the return value is a plain ``int`` (YES / NO / CANCEL) for
    full backward compatibility.
    """

    record_from_kwargs(
        kwargs, SEVERITY_SUCCESS, title, message, informative, detail, record=False
    )

    def create_dialog(**opts):
        return SuccessDialog(exit=cancel, **opts)

    dialog = _prepare_dialog(
        create_dialog,
        parent,
        title,
        message,
        detail,
        detail_visible_lines,
        informative,
        text_format,
        **kwargs,
    )
    _apply_ok_cancel_labels(dialog, ok_label, cancel_label)

    if timeout:  # temp message
        dialog.show()
        QTimer.singleShot(timeout, dialog.close)

    else:
        result = dialog.exec()
        mapped = OK if result == BaseMessageDialog.RESULT_OK else CANCEL
        return _with_checkbox(dialog, mapped)


def warning(
    parent: Optional[QWidget] = None,
    message: str = "",
    title: str = "Warning",
    cancel: bool = True,
    detail: Optional[str] = None,
    detail_visible_lines: Optional[int] = None,
    informative: Optional[str] = None,
    text_format: Optional[str] = None,
    ok_label: str = "OK",
    cancel_label: str = "Exit",
    **kwargs,
):
    """
    Pyface-compatible warning dialog using styled BaseMessageDialog.

    *ok_label* / *cancel_label* rename the affirmative and dismiss buttons
    (the latter only shown when ``cancel=True``).

        If *checkbox_text* is provided (via kwargs), a checkbox is added to the
    dialog and the return value becomes a ``(result, checked)`` tuple.
    Otherwise the return value is a plain ``int`` (YES / NO / CANCEL) for
    full backward compatibility.
    """

    record_from_kwargs(kwargs, SEVERITY_WARNING, title, message, informative, detail)

    def create_dialog(**opts):
        return WarningAlertDialog(exit=cancel, **opts)

    dialog = _prepare_dialog(
        create_dialog,
        parent,
        title,
        message,
        detail,
        detail_visible_lines,
        informative,
        text_format,
        **kwargs,
    )
    _apply_ok_cancel_labels(dialog, ok_label, cancel_label)

    result = dialog.exec()

    mapped = OK if result == BaseMessageDialog.RESULT_OK else CANCEL
    return _with_checkbox(dialog, mapped)


def disclaimer(
    parent=None,
    title: str = "Disclaimer",
    message: str = "Disclaimer text goes here.",
    ack_button_text: str = "I Understand",
    **kwargs,
):
    """
    Pyface-compatible disclaimer dialog using styled BaseMessageDialog.

        If *checkbox_text* is provided (via kwargs), a checkbox is added to the
    dialog and the return value becomes a ``(result, checked)`` tuple.
    Otherwise the return value is a plain ``int`` (YES / NO / CANCEL) for
    full backward compatibility.
    """

    dialog = DisclaimerDialog(parent, title, message, ack_button_text, **kwargs)

    result = dialog.exec()

    mapped = OK if result == BaseMessageDialog.RESULT_OK else CANCEL
    return _with_checkbox(dialog, mapped)


def error(
    parent: Optional[QWidget] = None,
    message: str = "",
    title: str = "Error",
    detail: Optional[str] = None,
    detail_visible_lines: Optional[int] = None,
    informative: Optional[str] = None,
    text_format: Optional[str] = None,
    ok_label: str = "OK",
    cancel_label: str = "Exit",
    **kwargs,
):
    """
    Pyface-compatible error dialog using styled BaseMessageDialog.

    *ok_label* / *cancel_label* rename the affirmative and dismiss buttons.

        If *checkbox_text* is provided (via kwargs), a checkbox is added to the
    dialog and the return value becomes a ``(result, checked)`` tuple.
    Otherwise the return value is a plain ``int`` (YES / NO / CANCEL) for
    full backward compatibility.
    """

    record_from_kwargs(kwargs, SEVERITY_ERROR, title, message, informative, detail)

    def create_dialog(**opts):
        return ErrorAlertDialog(
            error_details=None, **opts
        )  # Detail is handled by _prepare_dialog

    dialog = _prepare_dialog(
        create_dialog,
        parent,
        title,
        message,
        detail,
        detail_visible_lines,
        informative,
        text_format,
        **kwargs,
    )
    _apply_ok_cancel_labels(dialog, ok_label, cancel_label)

    result = dialog.exec()

    mapped = OK if result == BaseMessageDialog.RESULT_OK else CANCEL
    return _with_checkbox(dialog, mapped)


# Optional: FileDialog wrapper if needed
def file_dialog(
    parent: Optional[QWidget] = None,
    action: str = "open",
    default_path: str = "",
    wildcard: str = "All files (*.*)",
    **kwargs,
):
    """
    Pyface-compatible file dialog wrapper.

    Note: This is a placeholder. For full file dialog functionality,
    you may want to use PySide6.QtWidgets.QFileDialog directly or
    keep using pyface.api.FileDialog.

    Args:
        parent: Parent widget
        action: "open" or "save"
        default_path: Default file path
        wildcard: File filter wildcard
        **kwargs: Additional arguments

    Returns:
        File path if selected, None otherwise
    """
    # For now, delegate to Pyface's FileDialog when available.
    # In the future, could create a styled file dialog.
    if FileDialog is not None:
        if action == "open":
            dialog = FileDialog(
                parent=parent, default_path=default_path, wildcard=wildcard
            )
        else:
            dialog = FileDialog(
                parent=parent,
                default_path=default_path,
                wildcard=wildcard,
                action="save as",
            )
        if dialog.open() == PYFACE_FILE_OK:
            return dialog.path
        return None

    # Fallback to PySide6 QFileDialog
    if action == "open":
        path, _ = QFileDialog.getOpenFileName(
            parent, "Open File", default_path, wildcard
        )
    else:
        path, _ = QFileDialog.getSaveFileName(
            parent, "Save File", default_path, wildcard
        )
    return path if path else None


# Export all for easy import
__all__ = [
    "confirm",
    "choose",
    "information",
    "success",
    "warning",
    "error",
    "file_dialog",
    "YES",
    "NO",
    "OK",
    "CANCEL",
]
