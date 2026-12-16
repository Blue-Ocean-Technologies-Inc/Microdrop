# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free model edited by the Add Plugin Channel dialog.

Defaults to Owner + Channel entry on ``prefix.dev`` with one-click switching to
full-URL entry, unified paste parsing, pristine/touched error timing, and live
duplicate detection.
"""

# Enthought library imports.
from traits.api import Bool, Button, Enum, HasTraits, List, Str, observe

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_EDIT, ICON_LINK

# Local imports.
from .channels import (
    CHANNEL_RECOGNISED_MESSAGE,
    DUPLICATE_CHANNEL_MESSAGE,
    EMPTY_CHANNEL_NAME_MESSAGE,
    INVALID_CHANNEL_URL_MESSAGE,
    URL_MODE_REQUIRED_MESSAGE,
    compose_prefix_dev_url,
    normalize_channel_url,
    parse_channel_paste,
    split_prefix_dev_url,
    validate_channel_segment,
    validate_channel_url,
)

#: Mode-switch button tooltip and accessible name per active mode.
ENTER_URL_MODE_LABEL = "Enter full channel URL"
ENTER_NAMES_MODE_LABEL = "Enter owner and channel"


class ChannelUrlEntry(HasTraits):
    """Qt-free model edited by the Add Channel dialog, with live validation."""

    #: Active entry mode: ``"names"`` (Owner + Channel) or ``"url"`` (full URL).
    mode = Enum("names", "url")

    #: Optional prefix.dev owner name in Names mode.
    owner = Str()

    #: Required prefix.dev channel name in Names mode.
    channel_name = Str()

    #: Full channel URL in URL mode.
    url = Str()

    #: Already-added channel URLs used for live duplicate detection.
    existing_urls = List(Str)

    #: Interaction flags so required-field errors wait for blur or submission.
    owner_touched = Bool(False)
    channel_touched = Bool(False)
    url_touched = Bool(False)
    submit_attempted = Bool(False)

    #: Derived mode flags for declarative ``visible_when`` bindings.
    is_names_mode = Bool(True)
    is_url_mode = Bool(False)

    #: Glyph and tooltip/accessible name for the mode-switch button.
    mode_toggle_glyph = Str(ICON_LINK)
    mode_toggle_tooltip = Str(ENTER_URL_MODE_LABEL)

    #: Inline explanation when URL -> Names is refused for another host/path.
    mode_switch_message = Str()

    #: Live validation state flags driving the dialog's inline preview.
    is_valid = Bool(False)
    is_duplicate = Bool(False)
    is_error = Bool(False)
    is_neutral = Bool(True)

    #: Per-editor invalid flags used to highlight the offending input.
    owner_invalid = Bool(False)
    channel_invalid = Bool(False)
    url_invalid = Bool(False)

    #: Normalised destination shown when ``is_valid`` or ``is_duplicate``.
    normalized_url = Str()

    #: Recognition line, duplicate notice, mode notice, or inline error.
    validation_message = Str()

    #: Paste from clipboard (handled by AddChannelHandler).
    paste_url = Button()

    #: Switch between Names and URL entry modes.
    toggle_mode = Button()

    #: Jump to the existing tab when the channel is already added.
    open_existing = Button("Open existing channel")

    #: Set True when the user clicked ``open_existing`` instead of Add/Cancel.
    open_existing_requested = Bool(False)

    def traits_init(self):
        self._sync_mode_state()
        self._validate()

    def _sync_mode_state(self):
        names = self.mode == "names"
        self.is_names_mode = names
        self.is_url_mode = not names
        self.mode_toggle_glyph = ICON_LINK if names else ICON_EDIT
        self.mode_toggle_tooltip = (
            ENTER_URL_MODE_LABEL if names else ENTER_NAMES_MODE_LABEL
        )

    @observe("mode")
    def _on_mode_changed(self, event):
        self.mode_switch_message = ""
        self._sync_mode_state()
        self._validate()

    @observe("url")
    def _on_url_changed(self, event):
        if self.mode_switch_message:
            self.mode_switch_message = ""

        self._validate()

    @observe(
        "owner,channel_name,existing_urls,"
        "owner_touched,channel_touched,url_touched,submit_attempted"
    )
    def _on_inputs_changed(self, event):
        self._validate()

    @observe("toggle_mode")
    def _on_toggle_mode(self, event):
        self.switch_mode()

    def switch_mode(self):
        """Toggle between Names and URL mode; return True when the mode changed."""
        if self.mode == "names":
            composed = compose_prefix_dev_url(self.owner, self.channel_name)
            self.mode_switch_message = ""
            self.url = composed

            if not composed:
                self.url_touched = False

            self.mode = "url"

            return True

        split = split_prefix_dev_url(self.url)

        if split is None:
            self.mode_switch_message = URL_MODE_REQUIRED_MESSAGE
            self.validation_message = URL_MODE_REQUIRED_MESSAGE

            return False

        owner, channel = split
        self.mode_switch_message = ""
        self.owner = owner
        self.channel_name = channel

        if not owner and not channel:
            self.owner_touched = False
            self.channel_touched = False

        self.mode = "names"

        return True

    def apply_paste(self, text):
        """Parse pasted ``text`` and populate the appropriate mode and fields."""
        parsed = parse_channel_paste(text)

        if parsed is None:
            return False

        self.mode_switch_message = ""
        kind = parsed["kind"]

        if kind == "owner":
            self.owner = parsed["owner"]
            self.owner_touched = True
            self.mode = "names"
            self._validate()

            return True

        if kind == "names":
            self.owner = parsed["owner"]
            self.channel_name = parsed["channel"]
            self.owner_touched = True
            self.channel_touched = True
            self.mode = "names"
            self._validate()

            return True

        self.url = parsed["url"]
        self.url_touched = True
        self.mode = "url"
        self._validate()

        return True

    def mark_owner_blurred(self):
        """Record that the Owner field lost focus."""
        self.owner_touched = True

    def mark_channel_blurred(self):
        """Record that the Channel field lost focus."""
        self.channel_touched = True

    def mark_url_blurred(self):
        """Record that the URL field lost focus."""
        self.url_touched = True

    def attempt_submit(self):
        """Reveal any required-field error on attempted submit; return ``is_valid``."""
        self.submit_attempted = True
        self._validate()

        return self.is_valid

    def _set_state(
        self,
        *,
        valid=False,
        duplicate=False,
        error=False,
        neutral=False,
        owner_invalid=False,
        channel_invalid=False,
        url_invalid=False,
        normalized="",
        message="",
    ):
        self.is_valid = valid
        self.is_duplicate = duplicate
        self.is_error = error
        self.is_neutral = neutral
        self.owner_invalid = owner_invalid
        self.channel_invalid = channel_invalid
        self.url_invalid = url_invalid
        self.normalized_url = normalized
        self.validation_message = message

    def _validate(self):
        if self.mode == "names":
            self._validate_names()
        else:
            self._validate_url()

    def _validate_names(self):
        owner = self.owner.strip()
        channel = self.channel_name.strip()

        if owner:
            try:
                validate_channel_segment(owner, role="owner")
            except ValueError as exc:
                self._set_state(error=True, owner_invalid=True, message=str(exc))

                return

        if not channel:
            if self.channel_touched or self.submit_attempted:
                self._set_state(
                    error=True,
                    channel_invalid=True,
                    message=EMPTY_CHANNEL_NAME_MESSAGE,
                )
            else:
                self._set_state(neutral=True)

            return

        try:
            validate_channel_segment(channel, role="channel")
        except ValueError as exc:
            self._set_state(error=True, channel_invalid=True, message=str(exc))

            return

        composed = compose_prefix_dev_url(owner, channel)

        try:
            normalized = validate_channel_url(composed, self.existing_urls)
        except ValueError as exc:
            message = str(exc)

            if message == DUPLICATE_CHANNEL_MESSAGE:
                self._set_state(duplicate=True, normalized=composed, message=message)
            else:
                self._set_state(error=True, channel_invalid=True, message=message)

            return

        self._set_state(
            valid=True, normalized=normalized, message=CHANNEL_RECOGNISED_MESSAGE
        )

    def _validate_url(self):
        raw = self.url.strip()

        if not raw:
            if self.url_touched or self.submit_attempted:
                self._set_state(
                    error=True,
                    url_invalid=True,
                    message=INVALID_CHANNEL_URL_MESSAGE,
                )
            else:
                self._set_state(neutral=True)

            return

        try:
            normalized = validate_channel_url(raw, self.existing_urls)
        except ValueError as exc:
            message = str(exc)

            if message == DUPLICATE_CHANNEL_MESSAGE:
                self._set_state(
                    duplicate=True,
                    normalized=normalize_channel_url(raw),
                    message=message,
                )
            else:
                self._set_state(error=True, url_invalid=True, message=message)

            return

        self._set_state(
            valid=True,
            normalized=normalized,
            message=self.mode_switch_message or CHANNEL_RECOGNISED_MESSAGE,
        )
