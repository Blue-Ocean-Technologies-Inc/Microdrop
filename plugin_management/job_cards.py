# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Notification cards for background plugin jobs.

Each job gets one ``thread_id`` so its running, success, and failure posts
update a single card in place. Cards carry this process's ``origin``
(``SESSION_LISTENER_QUEUE``) and the ``plugins`` category so a remote GUI
drawer joined to the same broker ignores them.
"""

# Standard library imports.
import itertools

# Microdrop package imports.
from notifications.consts import (
    CATEGORY_PLUGINS,
    SEVERITY_ERROR,
    SEVERITY_INFO,
    SEVERITY_SUCCESS,
    SEVERITY_WARNING,
    notification_publisher,
)

# Microdrop utils imports.
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

# Local imports.
from .channels import channel_name, normalize_channel_url
from .consts import (
    DEFAULT_CHANNEL_TAB_LABEL,
    PKG,
    PLUGIN_CHANNEL_URL,
    PLUGIN_JOBS_CATEGORY_ID,
)
from .errors import ChannelAccessError, ChannelNotFoundError

#: Cap on a generic failure's first-line cause so long pixi output stays in
#: the log rather than overflowing the card.
_MAX_CAUSE_CHARS = 200

_card_counter = itertools.count(1)


def next_job_thread_id():
    """Return a unique ``thread_id`` for one plugin job's notification card."""
    return f"{PLUGIN_JOBS_CATEGORY_ID}.{next(_card_counter)}"


def channel_display_name(channel_url):
    """Human-readable channel name for a card's second line."""
    if not channel_url:
        return DEFAULT_CHANNEL_TAB_LABEL

    normalized = normalize_channel_url(channel_url)

    if normalized == normalize_channel_url(PLUGIN_CHANNEL_URL):
        return DEFAULT_CHANNEL_TAB_LABEL

    return channel_name(normalized)


def short_error_cause(error):
    """Short user-facing cause for a failed job card.

    ``ChannelAccessError`` keeps its sign-in sentence and
    ``ChannelNotFoundError`` keeps its own message. Generic ``InstallError``
    and other exceptions are trimmed to a single short line; full pixi output
    is logged by the job runner.
    """
    if isinstance(error, (ChannelAccessError, ChannelNotFoundError)):
        return str(error)

    text = str(error).strip()

    if not text:
        return type(error).__name__

    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")

    if len(first_line) > _MAX_CAUSE_CHARS:
        return f"{first_line[: _MAX_CAUSE_CHARS - 1].rstrip()}…"

    return first_line


def install_success_detail(applied_live, relaunch_reason=""):
    """Detail line for a finished install, reinstall, upgrade, or bulk update."""
    if applied_live:
        return "Enabled and ready to use."

    if relaunch_reason:
        return f"Relaunch MicroDrop to finish ({relaunch_reason})."

    return "Relaunch MicroDrop to finish."


def uninstall_success_detail(applied_live, relaunch_reason=""):
    """Detail line for a finished uninstall."""
    if applied_live:
        return "Removed and unloaded."

    if relaunch_reason:
        return f"Relaunch MicroDrop to finish ({relaunch_reason})."

    return "Relaunch MicroDrop to finish."


def target_label(name, version=""):
    """``"<name> <version>"`` when a version is known, else ``"<name>"``."""
    return f"{name} {version}" if version else name


class PluginJobCard:
    """Publishes in-place running / success / failure cards for one job."""

    def __init__(self, thread_id=None, post_notification=None):
        self.thread_id = thread_id or next_job_thread_id()
        self._post_notification = (
            post_notification
            if post_notification is not None
            else notification_publisher.publish
        )

    def post_running(self, title, detail=""):
        """Post the initial in-progress card (quiet: no toast pop-up)."""
        self._post(
            title=title,
            detail=detail,
            severity=SEVERITY_INFO,
            pop_up=False,
            needs_attention=False,
        )

    def post_success(self, title, detail=""):
        """Update the card in place with a completed outcome."""
        self._post(
            title=title,
            detail=detail,
            severity=SEVERITY_SUCCESS,
            pop_up=True,
            needs_attention=False,
        )

    def post_failure(self, title, error_or_detail):
        """Update the card in place with a failure that needs attention."""
        detail = (
            short_error_cause(error_or_detail)
            if isinstance(error_or_detail, BaseException)
            else str(error_or_detail)
        )

        self._post(
            title=title,
            detail=detail,
            severity=SEVERITY_ERROR,
            pop_up=True,
            needs_attention=True,
        )

    def _post(self, *, title, detail, severity, pop_up, needs_attention):
        payload = {
            "title": title,
            "detail": detail,
            "severity": severity,
            "category": CATEGORY_PLUGINS,
            "category_id": PLUGIN_JOBS_CATEGORY_ID,
            "source": PKG,
            "thread_id": self.thread_id,
            "pop_up": pop_up,
            "needs_attention": needs_attention,
            "origin": SESSION_LISTENER_QUEUE,
        }

        self._post_notification(payload)


def _plural_plugins(count):
    return f"{count} {'plugin' if count == 1 else 'plugins'}"


def _post_access_card(
    *,
    title,
    detail="",
    severity=SEVERITY_WARNING,
    pop_up=True,
    thread_id,
    post_notification=None,
):
    publish = (
        post_notification
        if post_notification is not None
        else notification_publisher.publish
    )
    publish(
        {
            "title": title,
            "detail": detail,
            "severity": severity,
            "category": CATEGORY_PLUGINS,
            "category_id": PLUGIN_JOBS_CATEGORY_ID,
            "source": PKG,
            "thread_id": thread_id,
            "pop_up": pop_up,
            "needs_attention": severity == SEVERITY_WARNING,
            "origin": SESSION_LISTENER_QUEUE,
        }
    )


def post_plugins_locked_card(locked_count, host="", *, post_notification=None):
    """Post a card announcing that private-channel plugins were locked."""
    prefix = f"{_plural_plugins(locked_count)} locked"
    title = f"{prefix} · Signed out of {host}." if host else f"{prefix}."
    _post_access_card(
        title=title,
        severity=SEVERITY_WARNING,
        pop_up=True,
        thread_id=f"{PKG}.access.locked",
        post_notification=post_notification,
    )


def post_plugins_deferred_card(*, post_notification=None):
    """Post a card announcing that locked plugins will stop when the protocol ends."""
    _post_access_card(
        title="Access locked. Plugins will stop when the protocol ends.",
        severity=SEVERITY_WARNING,
        pop_up=True,
        thread_id=f"{PKG}.access.deferred",
        post_notification=post_notification,
    )


def post_plugins_unlocked_card(
    unlocked_count, enabled_count, *, post_notification=None
):
    """Post a card announcing that private-channel plugins were unlocked."""
    title = f"{_plural_plugins(unlocked_count)} unlocked · {enabled_count} enabled."
    _post_access_card(
        title=title,
        severity=SEVERITY_SUCCESS,
        pop_up=True,
        thread_id=f"{PKG}.access.unlocked",
        post_notification=post_notification,
    )


def post_startup_locked_card(locked_count, *, post_notification=None):
    """Post one grouped startup card when private plugins start locked."""
    _post_access_card(
        title=f"{_plural_plugins(locked_count)} locked · Sign in to use.",
        detail="Open Manage Plugins to sign in to the required private channel.",
        severity=SEVERITY_WARNING,
        pop_up=True,
        thread_id=f"{PKG}.access.startup",
        post_notification=post_notification,
    )


def dispatch_access_notice(kind, payload, *, post_notification=None):
    """Route a ``PluginAccessFrontendController`` notice to its card helper."""
    if kind == "startup_locked":
        post_startup_locked_card(
            payload.get("locked_count", 0),
            post_notification=post_notification,
        )
    elif kind == "locked":
        post_plugins_locked_card(
            payload.get("locked_count", 0),
            payload.get("host", ""),
            post_notification=post_notification,
        )
    elif kind == "deferred":
        post_plugins_deferred_card(post_notification=post_notification)
    elif kind == "unlocked":
        post_plugins_unlocked_card(
            payload.get("unlocked_count", 0),
            payload.get("enabled_count", 0),
            post_notification=post_notification,
        )
