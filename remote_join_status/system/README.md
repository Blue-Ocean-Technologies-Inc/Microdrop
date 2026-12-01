# SSH enrollment helper (portable DropBot)

Portables ship with SSH password sign-in off. Adding a computer to one
(remote join) needs one password login, so the portable's MicroDrop offers
**Allow new computers to connect** in the remote-join status popup: it turns
password sign-in on for 10 minutes, then off again.

Only this helper runs as root; MicroDrop calls it through `sudo -n`.

| File | Installed as | Purpose |
|---|---|---|
| `microdrop-ssh-enrollment` | `/usr/local/sbin/microdrop-ssh-enrollment` (root, 0755) | `on` / `off` / `status`; prints JSON |
| `microdrop-ssh-enrollment.sudoers` | `/etc/sudoers.d/microdrop-ssh-enrollment` (root, 0440) | `portable-dropbot-user` may run the helper with exactly those three arguments |
| `microdrop-ssh-enrollment-boot.service` | `/etc/systemd/system/` (enabled) | Runs `off` at boot, before sshd starts, only if a window was left open |
| `install.sh` | — | Installs the three above; idempotent |

## Install

On the portable, from the MicroDrop checkout. The checkout belongs to the
MicroDrop user, so anything that could write to it could change what you
are about to run as root: review the files first. `git status` must show no
local changes, `git log -1` the commit you expect, and
`git verify-commit HEAD` checks a signed one. Then:

```bash
sudo bash remote_join_status/system/install.sh
```

It copies the helper out of the checkout (sudo must never run a file the
MicroDrop user can edit), validates the sudoers rule with `visudo -cf`
before it goes live, enables the boot unit, and prints the sha256 of each
file it installed (compare them with `sha256sum remote_join_status/system/*`
on a copy you trust) and the current state. Re-run it after the helper
changes. The sudoers rule names `portable-dropbot-user`; edit it first on a
card with another user.

Installing does not change `PasswordAuthentication`. A card that already has
password sign-in on keeps it on, and the boot unit leaves it on too; turn it
off with `sudo /usr/local/sbin/microdrop-ssh-enrollment off`.

## What the helper does

- Edits only the `PasswordAuthentication` line of
  `/etc/ssh/sshd_config.d/01-dropbot.conf` (adding it before any `Match`
  block, or creating the file, when missing), checks the result with
  `sshd -t`, then reloads `ssh`.
- `on` first writes the marker `/var/lib/microdrop-ssh-enrollment/window-open`
  (root, 0600) and schedules `off` on a transient systemd timer
  (`microdrop-ssh-enrollment-off.timer`, 600 s), so the window closes even if
  MicroDrop crashes; calling `on` again restarts the 10 minutes. If `sshd -t`
  rejects the result, `on` restores the file (password sign-in stays off).
- `off` fails closed: it writes `no` and never puts `yes` back. If `sshd -t`
  or the reload fails, `no` stays on disk (sshd reads it when it next
  starts), the failure is logged at `crit`, `off` exits non-zero, and the
  timer and marker stay: while a window is open, `off` runs again every 60 s
  until it succeeds. Only then are the timer and the marker removed.
- The boot unit runs `off` only while the marker exists, which closes a
  window a power cut left open and leaves a card whose password sign-in was
  set on deliberately alone.
- Each change is logged to the journal: `journalctl -t microdrop-ssh-enrollment`.

## Uninstall

```bash
sudo /usr/local/sbin/microdrop-ssh-enrollment off
sudo systemctl disable microdrop-ssh-enrollment-boot.service
sudo rm -r /usr/local/sbin/microdrop-ssh-enrollment /etc/sudoers.d/microdrop-ssh-enrollment \
    /etc/systemd/system/microdrop-ssh-enrollment-boot.service /var/lib/microdrop-ssh-enrollment
```

Without the helper the switch in MicroDrop is shown disabled, with the hint
"Not set up on this portable". When the helper takes longer than 30 s the
switch shows "The portable didn't answer in time" and keeps its last known
state.
