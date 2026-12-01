# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import json
import re
import socket
import subprocess
import warnings

# Third-party imports.
import dramatiq
from pydantic import ValidationError

# Enthought library imports.
from traits.api import HasTraits, Instance, provides

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    IDramatiqControllerBase,
    basic_listener_actor_routine,
    generate_class_method_dramatiq_listener_actor,
)
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.file_sync_helpers import Rsync
from microdrop_utils.listener_queue import is_other_process

# Local imports.
from .consts import (
    SSH_KEY_UPLOAD_ERROR,
    SSH_KEY_UPLOAD_SUCCESS,
    SSH_KEYGEN_ERROR,
    SSH_KEYGEN_SUCCESS,
    SSH_KEYGEN_WARNING,
    SYNC_EXCEPTIONS_TO_PASS,
    SYNC_EXPERIMENTS_ERROR,
    SYNC_EXPERIMENTS_STARTED,
    SYNC_EXPERIMENTS_SUCCESS,
    listener_name,
)
from .models import ExperimentsSyncRequest

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# Wall-clock budget for the entire rsync subprocess. Comfortably above the 15 s
# SSH ConnectTimeout so a slow-but-progressing transfer is not killed, while
# still bounding a stalled session so the UI is told within a reasonable window.
RSYNC_TIMEOUT_S = 120

# rsync exit code 255 == SSH transport failure. The patterns below classify the
# stderr tail into a user-actionable title.
_AUTH_FAIL_PATTERN = re.compile(r"permission denied", re.IGNORECASE)
_UNREACHABLE_PATTERN = re.compile(
    r"connection timed out|connection refused|no route to host|"
    r"could not resolve hostname|network is unreachable",
    re.IGNORECASE,
)


def _classify_rsync_stderr(returncode: int, stderr_tail: str) -> tuple[str, str]:
    """Map an rsync failure into a user-facing (title, text) pair.

    The frontend's error dialog renders the title prominently and the text
    below it, so the title is what the user reads first.
    """
    if _AUTH_FAIL_PATTERN.search(stderr_tail):
        return (
            "SSH authentication failed",
            "The remote host rejected the SSH key. Re-upload your public "
            "key via the SSH Key Portal, or verify the Key Name preference "
            "matches a key the remote host trusts.\n\n" + stderr_tail,
        )
    if _UNREACHABLE_PATTERN.search(stderr_tail):
        return (
            "Could not reach remote host",
            "The remote host did not accept the SSH connection. Check that "
            "the host is online, the IP/hostname is correct, and the SSH "
            "port is reachable.\n\n" + stderr_tail,
        )
    return (f"rsync exit {returncode}", stderr_tail)


# Bound for the pre-flight TCP probe. Short — we only want a quick "is the
# SSH port open" check; the full SSH handshake budget belongs to rsync.
SSH_REACHABILITY_TIMEOUT_S = 3.0


def _ssh_port_reachable(
    host: str, port: int, timeout_s: float = SSH_REACHABILITY_TIMEOUT_S
) -> tuple[bool, str]:
    """Return (reachable, error_text).

    Opens a TCP connection to ``host:port`` and closes it. Tests the SSH
    service is listening and accepting connections, which is more accurate
    than ICMP and works without admin privileges. ``error_text`` is empty
    on success and a short human-readable string on failure (suitable for
    the frontend error dialog).
    """
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True, ""
    except socket.gaierror as e:
        return False, f"Could not resolve hostname {host!r}: {e}"
    except socket.timeout:
        return False, (
            f"Timed out after {timeout_s:.0f}s waiting for {host}:{port} to accept "
            "a TCP connection."
        )
    except OSError as e:
        return False, f"{host}:{port} refused or unreachable: {e}"


def _asked_by_another_process(origin, request):
    """Return True, logging it, when ``origin`` names another process.

    Every process on the Redis gets the ssh requests, a joined portable's own
    MicroDrop included; only the asking one has the key, folder and password
    a request names.
    """
    if is_other_process(origin):
        logger.debug(f"Another process's {request} request ignored")

        return True

    return False


def _reply(reply, topic, origin):
    """Publish the dict ``reply`` on ``topic`` to the asking process
    ``origin``, whose dialogs alone act on it."""
    publish_message(json.dumps({**reply, "origin": origin}), topic)


@provides(IDramatiqControllerBase)
class SSHService(HasTraits):
    ###################################################################################
    # IDramatiqControllerBase Interface
    ###################################################################################

    dramatiq_listener_actor = Instance(dramatiq.Actor)
    name = listener_name

    def traits_init(self):
        logger.info("Starting SSH controls listener")
        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=listener_name, class_method=self.listener_actor_routine
        )

    def listener_actor_routine(self, message, topic):
        return basic_listener_actor_routine(
            self, message, topic, handler_name_pattern="_on_{topic}_request"
        )

    def _on_generate_keypair_request(self, message):
        # paramiko loads with the first SSH request, not with the plugin.
        from microdrop_utils import paramiko_helpers

        message_data = json.loads(message)
        origin = message_data.get("origin", "")

        if _asked_by_another_process(origin, "key generation"):
            return

        key_name = message_data.get("key_name")
        ssh_dir = message_data.get("ssh_dir")

        err_title = None
        err_msg = None

        try:
            with warnings.catch_warnings(record=True) as captured_warnings:
                pub_key_data, priv_key_path, pub_key_path = (
                    paramiko_helpers.generate_ssh_keypair(key_name, ssh_dir)
                )

                output = dict()
                output["pub_key_data"] = pub_key_data
                output["priv_key_path"] = priv_key_path
                output["pub_key_path"] = pub_key_path

                _reply(output, SSH_KEYGEN_SUCCESS, origin)

                if captured_warnings:
                    message = {
                        "title": "User Warning",
                        "text": str(captured_warnings[0].message),
                    }
                    _reply(message, SSH_KEYGEN_WARNING, origin)

        except FileNotFoundError as e:
            err_title = (
                "FileNotFoundError: Public key exists, but private key is missing"
            )
            err_msg = str(e)

        except OSError as e:
            err_title = "OSError: Failed to read/write public key"
            err_msg = str(e)

        except ValueError as e:  # Catch invalid key names, etc.
            err_title = "Bad Key name"
            err_msg = str(e)

        except Exception as e:
            err_title = "Exception: Failed to generate public key"
            err_msg = str(e)

        finally:
            if err_msg:
                message = {"title": err_title, "text": err_msg}
                _reply(message, SSH_KEYGEN_ERROR, origin)

    def _on_key_upload_request(self, config):
        """
        Uploads the public key to the server using password auth.
        'config' is a dict from the ViewModel's model.
        """
        from paramiko import AuthenticationException

        from microdrop_utils import paramiko_helpers

        config = json.loads(config)
        origin = config.get("origin", "")

        if _asked_by_another_process(origin, "key upload"):
            return

        pub_key = config.get("generated_pub_key")
        if not pub_key:
            _reply(
                {"text": "No key has been generated or read yet."},
                SSH_KEY_UPLOAD_ERROR,
                origin,
            )
            return

        if not all(
            [config["host"], config["port"], config["username"], config["password"]]
        ):
            _reply(
                {"text": "All connection fields are required."},
                SSH_KEY_UPLOAD_ERROR,
                origin,
            )
            return

        ssh_client = None
        try:
            # Use the helper function to connect
            ssh_client = paramiko_helpers.get_password_authenticated_client(
                host=config["host"],
                port=config["port"],
                username=config["username"],
                password=config["password"],
            )

            # Use the helper function to upload
            exit_status = paramiko_helpers.upload_public_key(ssh_client, pub_key)

            if exit_status == 0:
                _reply(
                    {
                        "text": (
                            f"Public key authorized on {config['host']}.\n"
                            "You can now try connecting with your private key."
                        )
                    },
                    SSH_KEY_UPLOAD_SUCCESS,
                    origin,
                )
            else:
                _reply(
                    {
                        "text": (
                            "The server failed to add the key. Check permissions "
                            "or see server logs."
                        )
                    },
                    SSH_KEY_UPLOAD_ERROR,
                    origin,
                )

        except AuthenticationException:
            _reply(
                {
                    "text": (
                        "Authentication Failed. Please check your username and "
                        "password."
                    )
                },
                SSH_KEY_UPLOAD_ERROR,
                origin,
            )

        except Exception as e:
            _reply(
                {"text": f"An unexpected error occurred: {e}"},
                SSH_KEY_UPLOAD_ERROR,
                origin,
            )

        finally:
            if ssh_client:
                ssh_client.close()

    def _on_sync_experiments_request(self, message):
        """Handler for ``ssh_service/request/sync_experiments``.

        Runs rsync over SSH as the local (frontend) host, pulling from
        the remote backend. Publishes a ``started`` ack on receipt and
        either ``success`` or ``error`` when the blocking rsync call
        completes. Blocks this dramatiq worker for the duration of the
        transfer (consistent with _on_key_upload_request).
        """
        try:
            model = ExperimentsSyncRequest.model_validate_json(message)
        except ValidationError as e:
            logger.error(e, exc_info=True)
            _reply(
                {"title": "Invalid sync request", "text": str(e)},
                SYNC_EXPERIMENTS_ERROR,
                "",
            )
            return

        if _asked_by_another_process(model.origin, "sync"):
            return

        # Pre-flight: TCP-connect to the SSH port. Fails in a few seconds when
        # the host is offline / wrong IP / wrong port, instead of waiting on
        # rsync's 15s ConnectTimeout. Auth failures still surface from rsync.
        reachable, reach_err = _ssh_port_reachable(model.host, model.port)
        if not reachable:
            logger.error(
                "SSH host %s:%s unreachable before sync: %s",
                model.host,
                model.port,
                reach_err,
            )
            _reply(
                {
                    "title": "Could not reach remote host",
                    "text": reach_err,
                },
                SYNC_EXPERIMENTS_ERROR,
                model.origin,
            )
            return

        _reply({"message": "Sync started"}, SYNC_EXPERIMENTS_STARTED, model.origin)

        try:
            result = Rsync().sync(
                src=model.src,
                dest=model.dest,
                identity=model.identity_path,
                ssh_port=model.port,
                archive=True,
                partial=True,
                verbose=True,
                capture_output=True,
                check=False,
                timeout=RSYNC_TIMEOUT_S,
            )
            if result.returncode != 0 or result.stderr:
                tail = (result.stderr or "")[-500:]
                logger.error(f"Rsync Exit: {result.returncode}; {tail}")

                if tail not in SYNC_EXCEPTIONS_TO_PASS:
                    title, text = _classify_rsync_stderr(result.returncode, tail)
                    _reply(
                        {"title": title, "text": text},
                        SYNC_EXPERIMENTS_ERROR,
                        model.origin,
                    )
                    return

                else:
                    logger.warning(f"This Exception is set to be ignored: {tail}")

            logger.info("Sync succeeded")
            _reply(
                {"message": "Sync complete."}, SYNC_EXPERIMENTS_SUCCESS, model.origin
            )

        except subprocess.TimeoutExpired:
            logger.error("Remote sync timed out after %s s", RSYNC_TIMEOUT_S)
            _reply(
                {
                    "title": "Connection timed out",
                    "text": (
                        f"Could not reach {model.username}@{model.host}:"
                        f"{model.port} within {RSYNC_TIMEOUT_S}s. Check that "
                        "the host is online and the SSH port is correct."
                    ),
                },
                SYNC_EXPERIMENTS_ERROR,
                model.origin,
            )
        except FileNotFoundError as e:
            logger.error(e, exc_info=True)
            _reply(
                {"title": "rsync executable not found", "text": str(e)},
                SYNC_EXPERIMENTS_ERROR,
                model.origin,
            )
        except Exception as e:
            logger.error("Remote sync failed")
            _reply(
                {"title": "Unexpected error", "text": str(e)},
                SYNC_EXPERIMENTS_ERROR,
                model.origin,
            )
