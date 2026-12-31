# Linux pilot checks

Use a clean checkout. From the repository root, run the following commands.

```bash
cd Linux
bash -n install.sh
python3 -IB tests/manifest.py --check
python3 -IB tests/check_firstboot.py
python3 -IB tests/check_setup.py
python3 -IB tests/check_notifications.py
python3 -B -m unittest discover -s tests -v
```

Review skipped tests separately. The notification check and unittest discovery can cover the same tests. Run integration checks that require `MT_ISOLATED_LINUX_TESTS=1` only in a disposable Linux environment with a C compiler, GNU tar, GNU coreutils, Perl and tmux. Never point them at production sessions, credentials or trading data.

After editing a payload file, review the change and run `python3 -IB tests/manifest.py` from Linux to regenerate SHA256SUMS and the manifest pin in launch.py. Rerun checks, publish the reviewed commit and generate new Termius snippets.

## Pilot acceptance

1. Generate both snippets from the exact published commit. Check their Bash syntax. Check that unknown installations are skipped and that inspection makes no application changes.
2. On an eligible pilot, compare application PIDs and session units before and after the Guardian update. Inspect the backup and confirm a second run is idempotent. Verify rollback using an isolated failure test.
3. For Duo, check both profile prompts, fresh Watchdog heartbeat, BotClient profile persistence, a private Telegram command and connected cores. For Core, check heartbeat progression and mode.
4. On a clean test VPS, verify automatic APT settings, both APT timers, all four needrestart exclusions, SSH protection and the first boot after reboot. Use a disposable system for restart and outage simulations.
5. Check warning deduplication after a Guardian restart and recovery after failed notification delivery. Confirm that technical restart details remain in the journal. Keep credentials and raw application logs out of public reports.
