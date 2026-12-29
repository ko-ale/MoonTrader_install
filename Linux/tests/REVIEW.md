# Linux installer checks

From the Linux directory, use an ordinary account with Bash, Python 3.10+, xz, a C compiler and tmux. No broker account, API credentials or VPS access is needed for offline tests.

```bash
bash -n install.sh
shellcheck install.sh
python3 -B tests/manifest.py --check
python3 -B -m unittest discover -s tests -v
python3 -B tests/bundle.py > /tmp/mt-test.sh
bash /tmp/mt-test.sh --check
bash /tmp/mt-test.sh --self-test
```

Run `python3 -B tests/manifest.py` after changing guardian.py or mt_health.py. Commit the new checksums and modules together.

test_bash.py exercises the Bash functions in a temporary directory. The process tests use disposable local executables and a simulated transport or a private tmux socket. Check all skips. The legacy directory holds the previous installer logic for historical regression tests only. No production path downloads or invokes those files.

## Disposable VPS

1. Prepare SSH and a firewall separately. Record the SSH port and firewall state. Do not use a production account or trading keys.
2. Run the Bash installer. Confirm that existing profiles abort a fresh install and that a failed download leaves no partial MoonTrader directory.
3. Check `fail2ban-client status sshd` and verify the SSH action port. Confirm that SSH and firewall settings remain under the external setup tool.
4. On separate clean snapshots, exercise all four modes. Check permissions, arguments, working directories and the first interactive launch. Verify that only ordinary MTCore automatic recovery requires a default profile.
5. Check detaching, reconnecting and stopping. Confirm that --stop suppresses recovery. With disposable BotClient processes only, check recovery after an unexpected exit without a crash file. In paired mode verify that the Watchdog PID does not change.
6. Verify Telegram delivery and retries with a dedicated test bot. Confirm the per-process restart limit. Check startup after a reboot with one member deliberately stopped.
7. Test --update-guardian. Compare settings and running application PIDs before and after the update. Never restart an active trading server for this test.
