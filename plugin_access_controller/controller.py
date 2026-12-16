# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Dramatiq request dispatch, probe scheduling, periodic re-checks, and status
publication for ``plugin_access_controller``."""

# Standard library imports.
import threading
from pathlib import Path

# Third-party imports.
import dramatiq
from pydantic import ValidationError

# Enthought library imports.
from apptools.preferences.api import Preferences
from traits.api import Bool, Callable, Float, HasTraits, Instance, Str
from traits.etsconfig.api import ETSConfig

# Microdrop package imports.
from microdrop_application.helpers import get_microdrop_redis_globals_manager
from plugin_management.consts import (
    PLUGIN_CHANNEL_URL,
    PLUGIN_CHANNELS_PREFERENCES_PATH,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    basic_listener_actor_routine,
    unregister_dramatiq_listener_actor,
)
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE
from microdrop_utils.plugin_access import get_environment_id
from microdrop_utils.plugin_ownership import plugin_distribution_names
from microdrop_utils.plugin_sources import (
    ProvenanceError,
    channel_host,
    channel_url_carries_credentials,
    installed_package_channels,
    normalize_channel_url,
)

# Local imports.
from .consts import (
    PROBE_ACTOR_MAX_BACKOFF_MS,
    PROBE_ACTOR_MAX_RETRIES,
    PROBE_ACTOR_MIN_BACKOFF_MS,
    PROBE_ACTOR_NAME,
    PROBE_ACTOR_TIME_LIMIT_MS,
    RECHECK_INTERVAL_S,
    AccessSnapshotRequest,
    CredentialsChangedMessage,
    RefreshAccessRequest,
    access_status_publisher,
    plugin_access_status_key,
)
from .services.channel_access_service import ChannelAccessService

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Filename of the user's added-channels preferences file under app home.
_PLUGIN_CHANNELS_FILENAME = "plugin_channels.ini"


def discover_local_channels(env_prefix=None, *, channels_file=None, package_names=None):
    """Return normalized channel URLs of locally installed plugin packages
    (``package_names``, default every distribution with a MicroDrop plugin
    entry point) and registered channel tabs, plus the built-in public channel.

    Used to constrain ``refresh`` requests so the backend never becomes an
    arbitrary URL fetcher.
    """
    if package_names is None:
        package_names = plugin_distribution_names()

    urls = [PLUGIN_CHANNEL_URL]
    prefs_path = (
        Path(channels_file)
        if channels_file is not None
        else Path(ETSConfig.application_home) / _PLUGIN_CHANNELS_FILENAME
    )

    if prefs_path.is_file():
        try:
            prefs = Preferences(filename=str(prefs_path))
            raw = prefs.get(f"{PLUGIN_CHANNELS_PREFERENCES_PATH}.channel_urls", "")

            if isinstance(raw, str) and raw.strip():
                # Apptools stores lists as repr strings.
                import ast

                parsed = ast.literal_eval(raw)

                if isinstance(parsed, (list, tuple)):
                    urls.extend(str(u) for u in parsed if u)

            elif isinstance(raw, (list, tuple)):
                urls.extend(str(u) for u in raw if u)

        except Exception as error:
            logger.debug(f"could not read registered channels: {error}")

    try:
        installed = installed_package_channels(
            env_prefix, strict=False, package_names=package_names
        )
        urls.extend(installed.values())

    except ProvenanceError as error:
        logger.debug(f"could not read installed package channels: {error}")

    normalized = [
        normalize_channel_url(url)
        for url in urls
        if url and not channel_url_carries_credentials(url)
    ]

    return list(dict.fromkeys(normalized))


def _default_publish_status(status_message):
    """Publish ``AccessStatusMessage`` over Dramatiq and mirror to app_globals."""
    payload = status_message.model_dump(mode="json")

    try:
        app_globals = get_microdrop_redis_globals_manager()
        app_globals[plugin_access_status_key(status_message.environment_id)] = (
            status_message.model_dump_json()
        )

    except Exception as error:
        logger.debug(f"could not write plugin access status to app_globals: {error}")

    try:
        access_status_publisher.publish(payload)

    except Exception as error:
        logger.warning(f"could not publish plugin access status: {error}")


class PluginAccessController(HasTraits):
    """Dispatches Dramatiq access messages to ``ChannelAccessService`` and
    schedules background probes and periodic 15-minute re-checks."""

    #: Display name used by ``basic_listener_actor_routine`` logs.
    name = Str("PluginAccessController")

    #: Persistent local installation id.
    environment_id = Str()

    #: This process's session listener queue.
    origin = Str(SESSION_LISTENER_QUEUE)

    #: Backend access service owning state, grace, and persistence.
    service = Instance(ChannelAccessService)

    #: Injectable channel discovery callable returning allowed channel URLs.
    discover_channels = Callable(discover_local_channels)

    #: Injectable status publication callable ``(AccessStatusMessage) -> None``.
    publish_status = Callable(_default_publish_status)

    #: Optional injectable probe scheduler ``(channel_url, gen, force) -> None``.
    #: When None, enqueues on the dedicated local Dramatiq ``probe_channel`` actor.
    schedule_probe = Callable(None)

    #: Periodic online re-check interval in seconds (default 15 minutes).
    recheck_interval_s = Float(RECHECK_INTERVAL_S)

    #: Whether periodic timer and probe actor are active.
    running = Bool(False)

    def _environment_id_default(self):
        return get_environment_id()

    def _service_default(self):
        return ChannelAccessService(
            environment_id=self.environment_id,
            origin=self.origin,
        )

    def __init__(self, **traits):
        super().__init__(**traits)
        self._stop_event = threading.Event()
        self._timer_thread = None
        self._probe_actor = None
        self._initial_probe_lock = threading.Lock()
        self._initial_probe_pending = set()
        self._initial_probe_complete = True

    def _publish_current_status(self):
        with self._initial_probe_lock:
            complete = self._initial_probe_complete

        self.publish_status(
            self.service.build_status_message(initial_probe_complete=complete)
        )

    def start(self, *, run_initial_probe=True):
        """Register the local probe actor, start periodic re-checks, and
        optionally schedule an initial startup probe."""
        if self.running:
            return

        self.running = True
        self._stop_event.clear()
        self._register_probe_actor()

        if run_initial_probe:
            with self._initial_probe_lock:
                self._initial_probe_pending = set()
                self._initial_probe_complete = False

            self._publish_current_status()

            # Discovery reads conda-meta: keep it off the GUI thread.
            threading.Thread(
                target=self._run_initial_probe,
                name="plugin-access-discovery",
                daemon=True,
            ).start()
        else:
            with self._initial_probe_lock:
                self._initial_probe_pending.clear()
                self._initial_probe_complete = True

            self._publish_current_status()

        self._timer_thread = threading.Thread(
            target=self._recheck_loop,
            name="plugin-access-recheck",
            daemon=True,
        )
        self._timer_thread.start()

    def _run_initial_probe(self):
        """Discover the local channels and probe each once."""
        try:
            targets = self.discover_channels()

        except Exception:
            logger.error("plugin channel discovery failed", exc_info=True)

            targets = []

        if not self.running:
            return

        with self._initial_probe_lock:
            self._initial_probe_pending = set(targets)
            self._initial_probe_complete = not targets

        if not targets:
            self._publish_current_status()

        for url in targets:
            self._enqueue_probe(url, force=False)

    def stop(self):
        """Stop the periodic re-check timer and unregister the probe actor."""
        if not self.running:
            return

        self.running = False
        self._stop_event.set()

        if self._timer_thread is not None:
            self._timer_thread.join(timeout=1.0)
            self._timer_thread = None

        unregister_dramatiq_listener_actor(PROBE_ACTOR_NAME)
        self._probe_actor = None
        self.service.flush()

    def _register_probe_actor(self):
        """Declare the dedicated local ``probe_channel`` actor with its own
        retry/backoff/time-limit options on ``self.origin``."""
        if self.schedule_probe is not None:
            return

        unregister_dramatiq_listener_actor(PROBE_ACTOR_NAME)

        @dramatiq.actor(
            actor_name=PROBE_ACTOR_NAME,
            queue_name=self.origin,
            max_retries=PROBE_ACTOR_MAX_RETRIES,
            min_backoff=PROBE_ACTOR_MIN_BACKOFF_MS,
            max_backoff=PROBE_ACTOR_MAX_BACKOFF_MS,
            time_limit=PROBE_ACTOR_TIME_LIMIT_MS,
        )
        def probe_channel(channel_url, expected_generation, force=False):
            self.execute_probe(
                channel_url,
                expected_generation=expected_generation,
                force=force,
            )

        self._probe_actor = probe_channel

    def execute_probe(self, channel_url, *, expected_generation=None, force=False):
        """Run one probe on ``self.service`` and publish updated status."""
        if channel_url_carries_credentials(channel_url):
            logger.warning("ignoring probe for channel URL with embedded credentials")

            return None

        normalized = normalize_channel_url(channel_url)
        rev_before = self.service.revision
        renewals_before = self.service.renewals_saved
        updated = self.service.probe_channel(
            normalized,
            expected_generation=expected_generation,
            force=force,
        )
        completed_initial = False

        with self._initial_probe_lock:
            if normalized in self._initial_probe_pending:
                self._initial_probe_pending.discard(normalized)

                if not self._initial_probe_pending:
                    self._initial_probe_complete = True
                    completed_initial = True

        # A saved renewal is republished at the same revision so running
        # frontends move their grace deadlines too.
        changed = updated is not None and (
            self.service.revision != rev_before
            or self.service.renewals_saved != renewals_before
        )

        if changed or completed_initial:
            self._publish_current_status()

        return updated

    def _enqueue_probe(self, channel_url, *, force=False):
        """Enqueue a probe for ``channel_url`` tagged with current generation."""
        if channel_url_carries_credentials(channel_url):
            logger.warning("ignoring enqueue for channel URL with embedded credentials")

            return

        normalized = normalize_channel_url(channel_url)
        gen = self.service.host_generation(channel_host(normalized))

        if self.schedule_probe is not None:
            self.schedule_probe(normalized, gen, force)

            return

        if self._probe_actor is not None:
            self._probe_actor.send(normalized, gen, force)
        else:
            self.execute_probe(normalized, expected_generation=gen, force=force)

    def schedule_recheck(self, channels=None, *, force=False):
        """Schedule probes for locally discovered channels (optionally filtered)."""
        allowed = [
            url
            for url in self.discover_channels()
            if url and not channel_url_carries_credentials(url)
        ]
        allowed_set = set(allowed)

        if channels:
            targets = [
                normalize_channel_url(url)
                for url in channels
                if url
                and not channel_url_carries_credentials(url)
                and normalize_channel_url(url) in allowed_set
            ]
        else:
            targets = allowed

        for url in targets:
            self._enqueue_probe(url, force=force)

        return targets

    def _recheck_loop(self):
        """Periodic 15-minute online re-check timer."""
        while not self._stop_event.wait(self.recheck_interval_s):
            if not self.running:
                break

            try:
                self.schedule_recheck()

            except Exception:
                logger.exception("periodic plugin access re-check failed")

    # --- Dramatiq listener entry point and topic handlers -----------------

    def handle_message(self, timestamped_message, topic):
        """Dispatch a routed Dramatiq message to ``_on_<topic>_triggered``."""
        basic_listener_actor_routine(self, timestamped_message, topic)

    def _on_refresh_triggered(self, timestamped_message):
        try:
            req = RefreshAccessRequest.model_validate_json(timestamped_message.content)

        except ValidationError as error:
            logger.warning(f"ignoring invalid refresh request: {error}")

            return

        if req.environment_id != self.environment_id:
            return

        self.schedule_recheck(channels=req.channels or None, force=req.force)

    def _on_snapshot_triggered(self, timestamped_message):
        try:
            req = AccessSnapshotRequest.model_validate_json(timestamped_message.content)

        except ValidationError as error:
            logger.warning(f"ignoring invalid snapshot request: {error}")

            return

        if req.environment_id != self.environment_id:
            return

        self._publish_current_status()

    def _on_credentials_changed_triggered(self, timestamped_message):
        try:
            msg = CredentialsChangedMessage.model_validate_json(
                timestamped_message.content
            )

        except ValidationError as error:
            logger.warning(f"ignoring invalid credentials_changed message: {error}")

            return

        if msg.environment_id != self.environment_id:
            return

        status_msg = self.service.record_credentials_changed(
            msg.host,
            msg.generation,
            msg.signed_out,
        )

        if status_msg is None:
            return

        if msg.signed_out:
            self.publish_status(status_msg)
        else:
            clean_host = msg.host.strip().lower()
            host_channels = [
                url
                for url in self.discover_channels()
                if channel_host(url) == clean_host
            ]
            self.schedule_recheck(channels=host_channels, force=True)
