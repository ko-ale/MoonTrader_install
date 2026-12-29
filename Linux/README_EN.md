# MoonTrader for Linux

[Русский](README.md) · [Test guide](tests/REVIEW.md)

Use a fresh, dedicated Ubuntu 20.04, 22.04, 24.04 or Debian 12 VPS with systemd, wget and an AMD64 or ARM64 CPU. Configure SSH, the host firewall and cloud rules separately before installation. Check the UDP port your core needs, usually 4242. Test without trading credentials first. Review the script before running the current master branch as root.

```bash
sudo su
wget -O - https://raw.githubusercontent.com/ko-ale/MoonTrader_install/master/Linux/install.sh | bash <(cat) </dev/tty
```

Confirm the installation user printed by the script. It uses SUDO_USER or the direct root login. Press Enter to accept English, Automatic and MTCore. In Custom, 1 and 2 select the archive source, 3 toggles chrony, 5 toggles Fail2Ban and 6 toggles Guardian. Firewall setup is external. Enter a server name and optionally a separate notification token and space-separated chat IDs. Configure BotClient itself on its first interactive start.

Bash uses wget and tar for the distribution. Only use trusted archives. The displayed archive checksum is informational. Guardian and its health observer are pinned by SHA-256 inside the installer. Both the launcher and monitoring use Python 3.8+ and tmux. The installer may create a 2 GiB swap file and configure chrony and UTC when selected. Existing installations are left in place. No automatic reboot.

| Mode | First start | Supervised recovery |
|---|---|---|
| 1. MTCore | `MoonTrader` | `--no-update`, requires a default or explicit profile |
| 2. Watchdog | `MoonTrader` | `--watchdog-mode --no-update`, no default profile required |
| 3. Telegram Bot Monitor | `MoonTrader` | BotClient/BotClient without MTCore arguments |
| 4. Both | `MoonTrader watchdog` then `MoonTrader monitor` | Independent sessions and restart budgets |

The first start is manual. For a fresh installation of mode 1, use `MoonTrader --no-update` to skip updates during a manual launch. Guardian uses MT_CORE_ARGS from `~/MTGuardian/MTGuardian.settings` for restarts. Watchdog and BotClient can recover from exits without a crash marker. A trading core requires a confirmed crash or reboot. Existing screen sessions are not adopted.

Detach with Ctrl+B then D. Use `MoonTrader --status`, `MoonTrader --attach` and `MoonTrader --stop`. In mode 4 specify a target, e.g. `MoonTrader monitor --stop`. Ctrl+C can trigger recovery. Use --stop for a deliberate shutdown. Previously managed processes can resume after reboot. After three automatic launches in ten minutes Guardian blocks further restarts. Check `journalctl -u mtguardian` if startup is unconfirmed or blocked. A hung but running process is not forcibly restarted.

For maintenance, download and inspect the same install.sh. Run `bash install.sh --repair-fail2ban` to repair the known malformed jail and verify the live SSH action port. Run `bash install.sh --update-guardian` only on compatible installations of this fork with separate tmux units. It preserves profiles, application files, settings and mode. It does not migrate upstream installations.
