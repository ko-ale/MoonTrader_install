# MoonTrader on Ubuntu 24.04

[Русский](README.md) · [Checks](tests/REVIEW.md)

## Termius

From the repository root in a clean checkout of a published commit, replace the sample hostnames with the exact names of the existing installations you intend to maintain. Keep the two generated snippets private.

```bash
rev=$(git rev-parse HEAD)
python3 -IB Linux/termius.py "$rev" core test-core-a test-core-b > /tmp/MT-Core.txt
python3 -IB Linux/termius.py "$rev" duo test-duo > /tmp/MT-Duo.txt
```

Save each file as a separate Termius snippet. Use one direct root SSH connection at a time outside tmux. Choose the correct snippet for that server. Hostnames restrict maintenance of existing installations. The digest checks cover the installer from this fork. MoonTrader application downloads are separate.

## Existing installations

Check backups and detach any application consoles with Ctrl+B, then D. Leave processes running. Stop on any unexpected version, role, hostname or PID. Keep the installation metadata intact.

- **Q** or Enter exits after inspection.
- **U** backs up and updates Guardian and the first boot helper, restarts the Guardian service and checks application identities. Existing APT and needrestart settings stay in place. The update includes rollback on failure. Avoid the older master branch updater.
- **P** finishes Duo profiles in existing managed sessions. The Duo update runs this separate step after a successful upgrade. If profile setup stops, check the prompts before retrying.

## Duo credentials

Menu letters accept either case. U and P collect required inputs before applying changes. Fresh installs collect them before package installation.

1. At the WATCHDOG client token menu, Enter or G creates a new 64-character lowercase hexadecimal token. Copy it, then press any key. Choose E to enter an existing token with exactly 64 ASCII letters or digits. Case is preserved. The helper supplies the value only to the verified Watchdog token prompt.
2. Use a separate Telegram control token and positive private Chat ID for BotClient. On an existing installation Enter at the BotClient token prompt skips it. Choose P later to finish.
3. Private files `MTGuardian/.watchdog-setup` and `MTGuardian/.duo-setup` retain pending inputs until the corresponding heartbeat or profile check passes. The generated token is visible in terminal history. Keep that part of the output private.

`BOT_PROMPT_OBSCURED` means background logging displaced the BotClient prompt. The helper sends nothing to it. Only for a known unconfigured BotClient, after the helper exits, use `MoonTrader monitor --stop`. Wait until `MoonTrader monitor --status` shows `Telegram Bot Monitor stopped`. Run `MoonTrader monitor </dev/null` from SSH, check `NEEDS_BOT_TOKEN`, then choose P. Watchdog keeps running.

## Fresh installation

Type **INSTALL** only on a clean test VPS with SSH access and a recovery console. The installer configures Fail2Ban, time sync and swap where needed. It disables periodic APT updates and masks both daily APT timers. It defers needrestart actions for mtguardian.service, moontrader-session.service and both Duo session services. Schedule security updates and restarts manually. The manual update policy can persist if a later installation step fails.

Prepare a Guardian notification token and chat IDs. Check firewall rules separately. Reconnect after the reboot.

- **Core** sets the hostname, Guardian and MTCore profile to the same name and launches with `--no-update`. Check `MoonTrader --status` and finish the application setup with `MoonTrader --attach`.
- **Duo** runs Watchdog and BotClient. Watchdog needs no license. Supply a separate BotClient token and a positive private Chat ID only at the local prompts. Setup data can remain in the private file `MTGuardian/.duo-setup` until profile verification. Keep secrets out of snippets and reports.

Look for `[OK] watchdog` with a current heartbeat and `[OK] monitor` with `profile=present`. Send `/help` in the private chat with BotClient and confirm the expected cores are connected. A managed PID alone cannot establish readiness.

On a listed pilot, repeat the check after three minutes and exit with Q. Verify application PIDs, heartbeat progress and notification state. Regenerate the snippet after a hostname change. Guardian stores notification state across service restarts. Inspect technical retries in `journalctl -u mtguardian --utc`. Simulate failures only in an isolated test environment.
