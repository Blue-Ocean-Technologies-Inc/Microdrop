# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The remote portal: an opt-in startup window that picks between running
MicroDrop locally and joining the MicroDrop a saved portable DropBot is
already running, over SSH.

Not an Envisage plugin: it runs before the application exists, from
``microdrop_utils.app_setup_helpers.microdrop_runner_setup``.
"""
