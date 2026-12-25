# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The SSH Key Portal's upload: log in once with the password, add the key.

It runs in the process whose window asked, so the password is never published
or logged; only the outcome text leaves this module.
"""

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _failure_reason(exc, password):
    """Return why the upload failed, without the password.

    Only network and SSH errors are quoted; the text of any other exception
    may hold the value it failed on.
    """
    from paramiko import SSHException

    if isinstance(exc, (SSHException, OSError)):
        return (str(exc) or type(exc).__name__).replace(password, "***")

    return type(exc).__name__


def upload_key_with_password(host, port, username, password, public_key):
    """Add ``public_key`` to the user's authorized keys on ``host``.

    Blocks on the network, so call it on a worker thread.

    Returns
    -------
    tuple of (bool, str)
        Whether the key was added, and the text to show the user.
    """
    # paramiko loads with the first upload, not with the plugin.
    from paramiko import AuthenticationException

    from microdrop_utils import paramiko_helpers

    ssh_client = None

    try:
        ssh_client = paramiko_helpers.get_password_authenticated_client(
            host=host, port=port, username=username, password=password
        )
        exit_status = paramiko_helpers.upload_public_key(ssh_client, public_key)

    except AuthenticationException:
        logger.error(f"SSH key upload to {host}: authentication failed")

        return (
            False,
            "Authentication Failed. Please check your username and password.",
        )

    except Exception as exc:
        reason = _failure_reason(exc, password)
        logger.error(f"SSH key upload to {host} failed: {reason}")

        return False, f"An unexpected error occurred: {reason}"

    finally:
        if ssh_client is not None:
            try:
                ssh_client.close()

            except Exception as exc:
                # The upload's outcome stands, and the caller waits for it.
                logger.warning(f"SSH connection not closed: {type(exc).__name__}")

    if exit_status != 0:
        logger.error(f"SSH key upload to {host}: remote exit status {exit_status}")

        return (
            False,
            "The server failed to add the key. Check permissions or see server logs.",
        )

    logger.info(f"SSH public key authorized on {host}")

    return (
        True,
        f"Public key authorized on {host}.\n"
        "You can now try connecting with your private key.",
    )
