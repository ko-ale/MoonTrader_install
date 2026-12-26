# MoonTrader and Guardian on Linux

[Russian guide](README.md) · [Review checklist](tests/REVIEW.md)

Use a dedicated Debian 12 or Ubuntu 22.04/24.04 host with systemd, OpenSSH, Python 3.8+, wget and APT on x86_64 or aarch64. Test your provider image without trading credentials first. Keep a recovery console available.

## Single-VPS test build

Use the installer from `master` below on an empty test host without trading credentials. Choose Quick installation → Role → **4. Watchdog + Telegram Bot Monitor**. Main menu item 4 updates Guardian.

To make a standalone bundle from a reviewed checkout, run `python3 -B tests/bundle.py > MoonTrader-duo.sh` in the Linux directory. Record `sha256sum MoonTrader-duo.sh` separately. After copying the file to the test host, compare the digest and run `bash MoonTrader-duo.sh --check` and `bash MoonTrader-duo.sh --self-test` as an ordinary user. Full process tests require Python 3.10+, tmux, a C compiler with headers and executable temporary storage. Check for skipped tests. The tests use stand-ins. For standalone installation, review SSH and firewall prerequisites below, then run `sudo su` and `bash MoonTrader-duo.sh --install` from the directory containing the verified bundle.

Launch `MoonTrader watchdog`, detach with Ctrl+B then D, then launch `MoonTrader monitor` and detach again. Run `MoonTrader --status` for both PIDs. Append `--attach`, `--status` or `--stop` to either role command. Each has a separate tmux server, systemd unit, state and restart budget. Stop both roles once when updating from an earlier test build. Both share the operator account, home directory, settings file, Guardian and distribution. Use a dedicated VPS for production Watchdog and reserve the pair for tests. Watchdog closes positions when it loses the core. Do not use menu items 3 and 6 while it runs with live keys. Stop both before updating the binaries. A single host failure takes down both processes. Keep the trading core elsewhere. There is no automatic conversion from a single role to the pair.

## Install

Open a direct SSH connection with a locally authorized key. Allow the chosen TCP port and MoonTrader UDP 4242 in your provider firewall. Keep the existing SSH port open until you verify the new one. Use the provider's normal account, such as ubuntu on Lightsail. Become root before running the installer.

```bash
sudo su
wget -O - https://raw.githubusercontent.com/ko-ale/MoonTrader_install/master/Linux/install.sh | bash <(cat) </dev/tty
```

This runs the current master branch as root. Read the code first. The bootstrap checks the hashes of its Python modules to detect mixed revisions. You still trust the bootstrap and MoonTrader CDN.

The installer identifies the original SSH account through the SSH process tree and journal, then checks the key fingerprint against the effective AuthorizedKeysFile. It stops on missing evidence, password logins and incompatible policies. Temporary cloud keys, certificates, custom MFA setups and sessions through screen or tmux may require manual preparation. Direct root SSH can stay disabled. Application files and services belong to the SSH account.

## Menu

When MTCore is running, including in Watchdog mode, items 3 and 6 require typing `YES`. Enter cancels the operation. Confirm any pending SSH changes or wait for rollback before starting another SSH setup.

1. Quick install. Choose a role. Guardian is on by default.
2. Custom install. Optionally turn Guardian off or supply a trusted HTTPS tar.xz archive and its expected SHA-256.
3. Server update. Verify SSH, upgrade APT packages without removals, repair Fail2Ban and update the controller and Guardian. Role, settings and app binaries stay in place. Schedule maintenance because packages can restart services.
4. Guardian update. On existing installations of this fork, the tmux server stays in a separate unit. Existing settings and enabled state are preserved.
5. Application update. Stop the application first. The previous installation is saved in a sibling .moontrader-backup-*/old directory. Local files absent from the new archive are carried over. Back up any changes to distributed files first.
6. SSH, UFW and Fail2Ban setup or port change.
7. Standalone Fail2Ban repair, also available on legacy firewall installations.
8. Read-only checks of SSH, UFW, Fail2Ban and installed services.
9. Exit.

New installs keep existing time sync and try chrony if needed. A 2 GiB swapfile is created when swap is absent, no swap entry or file exists, and at least 6 GiB is free. The script keeps snapd and Exim and never forces a reboot. Review /run/reboot-required and schedule downtime manually.

## SSH safety

Press Enter to keep the current port or enter a new one. Keep the first terminal open. After the change, establish a **new key-authenticated SSH connection** to the selected port and run the printed confirmation command there. Replace the server placeholder with your actual IP or hostname. The command makes the change permanent and enables Fail2Ban even if the first terminal is gone. In that case run the installer again to finish. An independent five-minute systemd timer reverts unconfirmed SSH and UFW changes. After an early reboot the mt-revert-boot service reverts them. Backups are under /var/lib/moontrader/backups.

The installer disables password and interactive logins and checks effective sshd settings, the listener and UFW. It preserves existing restrictions on direct root logins. Review old cloud rules and existing UFW exceptions yourself. Active netfilter-persistent or firewalld requires manual migration before enabling UFW. Server update leaves the firewall manager alone.

Fail2Ban repairs the exact legacy jail.local comma bug and writes 99-moontrader.local in jail.d. It validates configuration, service startup, sshd jail, action port and limits of three attempts within an hour and a one-day ban. The address of the current session is added to ignoreip and existing exceptions are kept. Use `-o IdentitiesOnly=yes -i <key>` if your agent holds many keys. Check noble-updates on Ubuntu 24.04 if the service fails importing asynchat.

## Operation

For one role, run `MoonTrader` manually for first setup. The roles launch MTCore with --no-update, Watchdog with --watchdog-mode --no-update, or Telegram Bot Monitor with ./BotClient in the BotClient directory. Configure BotClient in its own terminal. Optional Guardian alerts use separate Telegram credentials. The entered token is visible and stored as plaintext in ~/MTGuardian/MTGuardian.settings with mode 0600 under a 0700 directory. Protect terminal recordings, backups and the account.

Detach with Ctrl+B then D. Use `MoonTrader --attach`, `MoonTrader --status`, or `MoonTrader --stop`. Confirm that the application actually exited. The --no-update option is for MTCore and Watchdog. Do not stop moontrader-session* services while an application is running. Stop the application before the first migration from legacy Guardian. The installer will not replace a live legacy supervisor. Without metadata or settings you must select the existing role once.

The role and account live in /etc/moontrader/install.json. Settings are literal assignments. Shell code is never sourced. Stop the application and restart mtguardian.service after editing settings, then launch manually. A previously managed application may restart after reboot. Manual stop disarms restart. A trading profile can place orders.

Watchdog restarts after any exit except `--stop`, including Ctrl+C in its console. During the same boot, other roles require a fresh /tmp/PID.cscdat marker owned by the application user. BotClient may not produce that marker. It also restarts after losing its tmux server. After an MTCore self-restart, Guardian checks the previous PID in --wait4pid and follows the new process without a console only if the mode matches. A mode change triggers an alert. Undelivered Telegram alerts are retried for a day. Manual intervention is required on ambiguous exits, conflicts or missing default core profile. The limit is three restarts in ten minutes. PID, start time, executable, user and tmux pane must match. MTCore and Watchdog log warnings for missing heartbeat (120 seconds initially, 95 seconds subsequently), gaps, process suspension and error 162 do not trigger a kill. BotClient monitoring is process-based. Check actual API access, positions and orders independently. View events with `sudo journalctl -u mtguardian -n 100 --no-pager`.
