# MoonTrader and Guardian on Linux

[Russian guide](README.md) · [Review checklist](tests/REVIEW.md)

Use a dedicated Debian 12 or Ubuntu 22.04/24.04 host with systemd, OpenSSH, Python 3.8+, wget and APT on x86_64 or aarch64. Test your provider image without trading credentials first. Keep a recovery console available.

## Install

Open a direct SSH connection with a locally authorized key. Allow the chosen TCP port and MoonTrader UDP 4242 in your provider firewall. Keep the existing SSH port open until you verify the new one. Use the provider's normal account, such as ubuntu on Lightsail. Become root before running the installer.

```bash
sudo su
wget -O - https://raw.githubusercontent.com/ko-ale/MoonTrader_install/master/Linux/install.sh | bash <(cat) </dev/tty
```

This runs the current master branch as root. Read the code first. The bootstrap checks the hashes of its Python modules to detect mixed revisions. You still trust the bootstrap and MoonTrader CDN.

The installer identifies the original SSH account through the SSH process tree and journal, then checks the key fingerprint against the effective AuthorizedKeysFile. It stops on missing evidence, password logins and incompatible policies. Temporary cloud keys, certificates, custom MFA setups and sessions through screen or tmux may require manual preparation. Direct root SSH can stay disabled. Application files and services belong to the SSH account.

## Menu

1. Quick install. Choose a role. Guardian is on by default.
2. Custom install. Optionally turn Guardian off or supply a trusted HTTPS tar.xz archive.
3. Server update. Verify SSH, upgrade APT packages without removals, repair Fail2Ban and update the controller and Guardian. Role, settings and app binaries stay in place. Schedule maintenance because packages can restart services.
4. Guardian update. On existing installations of this fork, the tmux server stays in a separate unit. Existing settings and enabled state are preserved.
5. Application update. Stop the application first. The previous installation is saved in a sibling .moontrader-backup-*/old directory. Local files absent from the new archive are carried over. Back up any changes to distributed files first.
6. SSH, UFW and Fail2Ban setup or port change.
7. Standalone Fail2Ban repair, also available on legacy firewall installations.
8. Read-only checks of SSH, UFW, Fail2Ban and installed services.
9. Exit.

New installs keep existing time sync and try chrony if needed. A 2 GiB swapfile is created when swap is absent, no swap entry or file exists, and at least 6 GiB is free. The script keeps snapd and Exim and never forces a reboot. Review /run/reboot-required and schedule downtime manually.

## SSH safety

Press Enter to keep the current port or enter a new one. Keep the first terminal open. After the change, establish a **new key-authenticated SSH connection** to the selected port and run the printed confirmation command there. Replace the server placeholder with your actual IP or hostname. Return to the first terminal and wait for completion. An independent five-minute systemd timer reverts unconfirmed SSH and UFW changes. Do not reboot while the timer is pending. Backups are under /var/lib/moontrader/backups.

The installer disables password and interactive logins and checks effective sshd settings, the listener and UFW. It preserves existing restrictions on direct root logins. Review old cloud rules and existing UFW exceptions yourself. Active netfilter-persistent or firewalld requires manual migration before enabling UFW. Server update leaves the firewall manager alone.

Fail2Ban repairs the exact legacy jail.local comma bug and writes 99-moontrader.local in jail.d. It validates configuration, service startup, sshd jail, action port and limits of three attempts within an hour and a one-day ban. Check noble-updates on Ubuntu 24.04 if the service fails importing asynchat.

## Operation

Run `MoonTrader` manually for first setup. The roles launch MTCore with --no-update, Watchdog with --watchdog-mode --no-update, or Telegram Bot Monitor with ./BotClient in the BotClient directory. Configure BotClient in its own terminal. Optional Guardian alerts use separate Telegram credentials. The entered token is visible and stored as plaintext in ~/MTGuardian/MTGuardian.settings with mode 0600 under a 0700 directory. Protect terminal recordings, backups and the account.

Detach with Ctrl+B then D. Use `MoonTrader --attach`, `MoonTrader --status`, or `MoonTrader --stop`. Confirm that the application actually exited. The --no-update option is for MTCore and Watchdog. Do not stop moontrader-session.service while an application is running. Stop the application before the first migration from legacy Guardian. The installer will not replace a live legacy supervisor. Without metadata or settings you must select the existing role once.

The role and account live in /etc/moontrader/install.json. Settings are literal assignments. Shell code is never sourced. Stop the application and restart mtguardian.service after editing settings, then launch manually. A previously managed application may restart after reboot. Manual stop disarms restart. A trading profile can place orders.

During the same boot, restarts require a fresh /tmp/PID.cscdat marker owned by the application user. BotClient may not produce it. Manual intervention is required on ambiguous exits, conflicts or missing default core profile. The limit is three restarts in ten minutes. PID, start time, executable, user and tmux pane must match. MTCore and Watchdog log warnings for missing heartbeat (120 seconds initially, 95 seconds subsequently), gaps, process suspension and error 162 do not trigger a kill. BotClient monitoring is process-based. Check actual API access, positions and orders independently. View events with `sudo journalctl -u mtguardian -n 100 --no-pager`.
