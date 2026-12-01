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
| `microdrop-ssh-enrollment-boot.service` | `/etc/systemd/system/` (enabled) | Runs `off` at boot, before sshd starts |
| `install.sh` | — | Installs the three above; idempotent |

## Install

On the portable, from the MicroDrop checkout:

```bash
sudo bash remote_join_status/system/install.sh
```

It copies the helper out of the checkout (sudo must never run a file the
MicroDrop user can edit), validates the sudoers rule with `visudo -cf`
before it goes live, enables the boot unit and prints the current state.
Re-run it after the helper changes. The sudoers rule names
`portable-dropbot-user`; edit it first on a card with another user.

## What the helper does

- Edits only the `PasswordAuthentication` line of
  `/etc/ssh/sshd_config.d/01-dropbot.conf` (adding it before any `Match`
  block, or creating the file, when missing), checks the result with
  `sshd -t`, restores the file if that fails, then reloads `ssh`.
- `on` first schedules `off` on a transient systemd timer
  (`microdrop-ssh-enrollment-off.timer`, 600 s), so the window closes even if
  MicroDrop crashes; calling `on` again restarts the 10 minutes.
- `off` cancels the timer. The boot unit closes a window a power cut left
  open.
- Each change is logged to the journal: `journalctl -t microdrop-ssh-enrollment`.

## Uninstall

```bash
sudo /usr/local/sbin/microdrop-ssh-enrollment off
sudo systemctl disable microdrop-ssh-enrollment-boot.service
sudo rm /usr/local/sbin/microdrop-ssh-enrollment /etc/sudoers.d/microdrop-ssh-enrollment \
    /etc/systemd/system/microdrop-ssh-enrollment-boot.service
```

Without the helper the switch in MicroDrop is shown disabled, with the hint
"Not set up on this portable".
