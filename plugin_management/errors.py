# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Exceptions raised by plugin installation, channel listing, and environment
inspection."""


class InstallError(Exception):
    """A pixi command failed or a channel package could not be installed."""


class ChannelAccessError(InstallError):
    """The channel refused the request with HTTP ``status`` (401 or 403):
    it is private and needs a sign-in."""

    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class ChannelNotFoundError(InstallError):
    """Listing the channel answered HTTP 404: nothing is at its address,
    so signing in cannot help."""
