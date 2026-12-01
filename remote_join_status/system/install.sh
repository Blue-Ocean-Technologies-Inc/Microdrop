#!/bin/bash
# (C) Copyright 2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved. AGPL-3.0, see LICENSE.
#
# Install the SSH enrollment helper on a portable DropBot. Idempotent: run it
# again after pulling a new version.
#
#   sudo bash remote_join_status/system/install.sh
#
# The helper is copied out of the checkout: sudo must never run a file the
# MicroDrop user can edit. The checkout itself is that user's, so review
# these files before running this as root (see README.md). It leaves sshd's
# PasswordAuthentication as it is.

set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
readonly HERE
readonly HELPER=/usr/local/sbin/microdrop-ssh-enrollment
readonly SUDOERS=/etc/sudoers.d/microdrop-ssh-enrollment
readonly BOOT_UNIT=microdrop-ssh-enrollment-boot.service

((EUID == 0)) || {
    echo "Run as root: sudo bash $0" >&2
    exit 1
}

install -o root -g root -m 0755 "$HERE/microdrop-ssh-enrollment" "$HELPER"

# Validated under a name sudo ignores (it contains a dot), then moved in, so
# a bad rule never reaches the live sudoers.
staged=$(mktemp /etc/sudoers.d/.microdrop-ssh-enrollment.XXXXXX)
trap 'rm -f "$staged"' EXIT

install -o root -g root -m 0440 "$HERE/microdrop-ssh-enrollment.sudoers" "$staged"
visudo -cf "$staged"
mv -f "$staged" "$SUDOERS"

install -o root -g root -m 0644 "$HERE/$BOOT_UNIT" "/etc/systemd/system/$BOOT_UNIT"
systemctl daemon-reload
systemctl enable "$BOOT_UNIT"

echo "Installed (sha256):"
sha256sum "$HELPER" "$SUDOERS" "/etc/systemd/system/$BOOT_UNIT"

echo
echo "Password sign-in was left as it is. Current state:"
"$HELPER" status

cat <<EOF

Note: installing does not turn password sign-in on or off. If "enabled" is
true above, it stays on until someone turns it off: the boot unit closes
only a window MicroDrop's switch opened. To turn it off now:

    sudo $HELPER off
EOF
