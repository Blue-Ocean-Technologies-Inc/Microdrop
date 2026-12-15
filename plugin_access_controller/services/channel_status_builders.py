# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure builders of ``ChannelStatus`` values for ``ChannelAccessService``."""

# Standard library imports.
from datetime import timezone

# Microdrop utils imports.
from microdrop_utils.plugin_access_decisions import LOCK_NOT_FOUND
from microdrop_utils.plugin_sources import channel_name

# Local imports.
from ..consts import ChannelEligibility, ChannelStatus, ChannelVisibility

#: Eligibilities under which a private channel's plugins may load.
GRANTED = (ChannelEligibility.ALLOWED, ChannelEligibility.GRACE)


def format_utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def locked_status(channel_url, visibility, generation, reason):
    """Return a locked ``ChannelStatus`` carrying no grant."""
    return ChannelStatus(
        channel_url=channel_url,
        visibility=visibility,
        eligibility=ChannelEligibility.LOCKED,
        reason=reason,
        generation=generation,
    )


def not_found_status(channel_url, generation):
    """Return the locked status of a private channel its host reports missing."""
    return ChannelStatus(
        channel_url=channel_url,
        visibility=ChannelVisibility.PRIVATE,
        eligibility=ChannelEligibility.LOCKED,
        reason="Channel not found (HTTP 404).",
        generation=generation,
        lock_kind=LOCK_NOT_FOUND,
    )


def grace_status(channel_url, previous):
    """Return ``previous``'s private grant, unchanged, as offline grace."""
    return previous.model_copy(
        update={
            "channel_url": channel_url,
            "visibility": ChannelVisibility.PRIVATE,
            "eligibility": ChannelEligibility.GRACE,
            "reason": "Offline; using cached channel access.",
        }
    )


def unverified_sign_in(status):
    """Lock a grant read from disk whose new sign-in was never confirmed."""
    if status.revalidation_pending and status.eligibility in GRANTED:
        name = channel_name(status.channel_url)

        return locked_status(
            status.channel_url,
            status.visibility,
            status.generation,
            f"Verifying the new sign-in for {name}.",
        )

    return status
