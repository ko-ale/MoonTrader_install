"""Regression tests for the audit findings H1-H5, M1-M5, L1 and L2. No live services."""

import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from test_duo import Duo
from test_install import LIVE_TESTS, Sandbox, archive_member
import guardian as g
import install as app
import release
import security as sec

# Stand-in for MTCore. SIGUSR2 repeats its self-restart: a new process with --wait4pid.
CORE = r"""
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
static volatile sig_atomic_t restart;
static void handler(int s) { restart = 1; }
int main(int argc, char **argv) {
    char pid[20], *args[20];
    int n = 0;
    signal(SIGUSR2, handler);
    alarm(45);
    while (!restart) pause();
    snprintf(pid, sizeof pid, "%d", getpid());
    for (int i = 0; i < argc; i++)
        if (!DROP_MODE || strcmp(argv[i], "--watchdog-mode")) args[n++] = argv[i];
    args[n++] = "--wait4pid";
    args[n++] = pid;
    args[n] = 0;
    signal(SIGHUP, SIG_IGN);
    if (!fork()) { setsid(); execv(argv[0], args); }
    return 0;
}
"""


class Fail2Ban(Sandbox):
    def run_with(self, dump, remote="192.0.2.1"):
        self.mock(sec, "active", return_value=True)
        self.mock(sec, "check_jail")
        self.calls = self.mock(
            sec, "run", side_effect=lambda *a, **k: dump if a[-1] == "-d" else "enabled"
        )
        with redirect_stdout(io.StringIO()):
            sec.fail2ban(22, remote)
        return sec.JAIL.read_text()

    def test_administrator_is_ignored_and_other_entries_survive(self):
        dump = "['set', 'syslogsocket', 'auto']\n['set', 'sshd', 'addignoreip', '127.0.0.1/8', '203.0.113.7']\n"
        self.assertIn("ignoreip = 127.0.0.1/8 203.0.113.7 192.0.2.1\n", self.run_with(dump))

    def test_second_address_is_added(self):
        self.run_with("")
        self.assertIn("ignoreip = 192.0.2.1 198.51.100.4\n", self.run_with("", "198.51.100.4"))

    def test_no_restart_without_changes(self):
        self.run_with("")
        self.run_with("")
        self.assertNotIn("restart", [c.args[1] for c in self.calls.call_args_list])

    def test_mapped_address(self):
        self.assertIn("ignoreip = 192.0.2.9\n", self.run_with("", "::ffff:192.0.2.9"))


class Confirmation(Sandbox):
    def setUp(self):
        super().setUp()
        self.mock(sec, "BOOT_REVERT", self.root / "mt-revert-boot.service")
        self.calls = self.mock(sec, "run", return_value="")
        self.meta = dict(user="ubuntu", port=22, after=1, udp=4242, socket=False, ufw=False)
        self.meta["from"] = ["192.0.2.1", 1]
        sec.atomic(self.root / "pending", json.dumps(self.meta))

    def test_second_setup_leaves_first_rollback_intact(self):
        sec.arm(self.root)
        original = sec.BOOT_REVERT.read_bytes()
        self.calls.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "previous SSH"):
            sec.harden(self.s, 2222, 4242, "prompt")
        self.calls.assert_not_called()
        self.assertEqual(original, sec.BOOT_REVERT.read_bytes())

    def test_unchanged_rules_still_enable_ufw_at_boot(self):
        self.mock(sec, "MAIN", self.settings)
        self.settings.write_text("")
        sec.DROP.write_text("managed")
        self.mock(sec, "ssh_config", return_value="managed")
        self.mock(sec, "fw_ok", return_value=True)
        self.mock(sec, "verify_ssh")
        sec.harden(self.s, 22, 4242, "prompt")
        self.assertIn(("systemctl", "enable", "ufw"), [c.args for c in self.calls.call_args_list])

    def test_confirm_is_final_without_the_first_terminal(self):
        self.s.login_start = 5
        self.mock(sec, "session", return_value=self.s)
        self.mock(sec, "verify_ssh")
        self.mock(sec, "fw_ok", return_value=True)
        self.mock(sec, "fail2ban")
        restore = self.mock(sec, "restore")
        with redirect_stdout(io.StringIO()):
            sec.arm(self.root)
            self.assertTrue(sec.BOOT_REVERT.exists())
            sec.confirm(self.root)
            sec.rollback(self.root)
        restore.assert_not_called()
        self.assertFalse(sec.BOOT_REVERT.exists())
        timer = f"mt-revert-{self.root.name}.timer"
        self.assertIn(("systemctl", "stop", timer), [c.args for c in self.calls.call_args_list])
        sec.fail2ban.assert_called_once_with(22, "192.0.2.1")

    def test_unconfirmed_change_is_reverted_after_reboot(self):
        restore = self.mock(sec, "restore")
        with redirect_stdout(io.StringIO()):
            sec.arm(self.root)
            unit = sec.BOOT_REVERT.read_text()
            self.assertIn(f"ExecStart=/usr/bin/python3 -I {self.root}/security.py rollback", unit)
            self.assertIn(f"ConditionPathExists={self.root}/pending", unit)
            sec.rollback(self.root)
        self.assertEqual(restore.call_count, 2)
        self.assertFalse((self.root / "pending").exists())
        self.assertFalse(sec.BOOT_REVERT.exists())


class Alerts(Duo):
    def test_failed_alert_is_repeated_until_delivered(self):
        settings = dict(TG_API_TOKEN="1:fixture", TG_CHAT_ID="7 8")
        self.mock(self.w, "step", return_value=["WARN PROCESS_STOPPED"])
        send = self.mock(g, "deliver", side_effect=[(True, 0), (False, 30), (False, 0), (True, 0)])
        failed = set()

        def run(notices, when):
            notices._dispatch = notices._send
            with patch.object(g.time, "monotonic", return_value=when), redirect_stdout(io.StringIO()):
                g.watch_cycle([self.w], failed, notices)
            self.assertFalse(notices.fault)

        notices = g.Notices(settings)
        run(notices, 0)
        run(notices, 1)  # persist delivery and rate-limit receipts
        self.assertEqual([x.args[1] for x in send.call_args_list], ["7", "8"])
        self.assertNotIn("fixture", notices.path.read_text())
        self.assertEqual(notices.path.stat().st_mode & 0o777, 0o600)
        notices = g.Notices(settings)
        run(notices, 30)
        self.assertEqual(send.call_count, 2)
        run(notices, 31)
        run(notices, 32)
        run(notices, 41)
        self.assertEqual(send.call_count, 3)
        run(notices, 42)
        run(notices, 43)
        run(g.Notices(settings), 400)
        self.assertEqual([x.args[1] for x in send.call_args_list], ["7", "8", "8", "8"])
        self.assertTrue(all(not box for box in notices.engine.data["boxes"].values()))
        self.assertFalse(notices.engine.data["wait"])


class Recovery(Duo):
    def setUp(self):
        super().setUp()
        self.mock(g, "processes", return_value=[])
        self.mock(g, "pane", return_value="")
        self.mock(g, "marker", return_value=False)
        self.host = self.mock(g, "server_pid", return_value="50")
        for guard in (self.w, self.m):
            self.mock(guard, "start")
            rec = dict(boot=g.BOOT, role=guard.role, pid=2**22 + 5, start=1, since=1, server="50")
            g.save({"running": rec}, guard.key)

    def test_watchdog_and_monitor_restart_without_marker(self):
        self.assertIn("RESTART", self.w.step()[0])
        self.assertIn("RESTART", self.m.step()[0])
        self.m.start.assert_called_once()

    def test_core_with_no_profile_never_restarts_after_tmux_loss(self):
        self.settings.write_text("MT_ROLE=core\nMT_CORE_DIR=/x\nMT_CORE_ARGS=--no-update\n")
        core = g.Guardian("core")
        self.mock(core, "start")
        rec = dict(boot=g.BOOT, role="core", pid=2**22 + 5, start=1, since=1, server="49")
        g.save({"running": rec})
        self.assertIn("Manual start", core.step()[0])
        core.start.assert_not_called()

    def test_launch_waits_for_tmux(self):
        self.host.return_value = ""
        self.assertEqual(
            [e for _ in range(12) for e in self.w.step()].count(
                "WARN tmux server is down, launch postponed"
            ),
            1,
        )
        self.assertIn("running", g.read_state("watchdog"))
        self.host.return_value = "51"
        self.assertIn("RESTART", self.w.step()[0])
        self.assertIn("RESTART", self.m.step()[0])

    def test_stop_of_dead_process_clears_the_record(self):
        with redirect_stdout(io.StringIO()):
            self.w.stop(g.read_state("watchdog"))
        self.assertEqual(self.w.step(), [])
        self.w.start.assert_not_called()


class Options(Duo):
    def test_successor_must_wait_for_this_pid(self):
        self.mock(self.w, "relevant_pids", return_value=[300])
        self.mock(self.w, "same_program", return_value=True)
        self.mock(g.health, "identity", return_value=(99, "S"))
        args = self.mock(g, "command_line")
        rec = dict(pid=42, start=80, boot=g.BOOT, role="watchdog")
        for flags, expected in (
            (["--wait4pid", "420"], None),
            (["--wait4pid"], None),
            (["--wait4pid", "42", "--wait4pid", "53"], None),
            (["--wait4pid", "53", "--wait4pid", "42"], 300),
            (["--wait4pid=42"], 300),
        ):
            args.return_value = ["MTCore", "--watchdog-mode", *flags]
            self.assertEqual(self.w.successor(rec), expected)
        self.assertIsNone(self.w.successor(dict(rec, role="core")))

    def test_unrelated_core_never_receives_stop(self):
        self.mock(self.w, "relevant_pids", return_value=[300])
        self.mock(self.w, "same_program", return_value=True)
        self.mock(g.health, "identity", return_value=(99, "S"))
        self.mock(g, "command_line", return_value=["MTCore", "--watchdog-mode", "--wait4pid", "41"])
        kill = self.mock(g.os, "kill")
        rec = dict(pid=42, start=80, boot=g.BOOT, role="watchdog", since=1)
        with self.assertRaisesRegex(RuntimeError, "not the one"):
            self.w.stop({"running": rec})
        kill.assert_not_called()

    def test_live_mtcore_requires_confirmation_before_changes(self):
        self.mock(app, "processes", return_value=[101])
        secure = self.mock(app, "secure")
        plan = self.mock(app, "plan", side_effect=RuntimeError("plan reached"))
        for mode in (3, 6):
            with patch("builtins.input", return_value=""), self.assertRaisesRegex(RuntimeError, "Cancelled"):
                app.maintenance(self.s, mode)
        secure.assert_not_called()
        plan.assert_not_called()
        with patch("builtins.input", return_value="YES"):
            app.maintenance(self.s, 6)
            with self.assertRaisesRegex(RuntimeError, "plan reached"):
                app.maintenance(self.s, 3)
        secure.assert_called_once_with(self.s)
        plan.assert_called_once_with(self.s, 3)

    def test_no_confirmation_without_core(self):
        self.mock(app, "processes", return_value=[])
        secure = self.mock(app, "secure")
        with patch("builtins.input", side_effect=AssertionError):
            app.maintenance(self.s, 6)
        secure.assert_called_once_with(self.s)

    def test_watchdog_flag_cannot_be_an_option_value(self):
        bad = "--profile --watchdog-mode --no-update"
        with self.assertRaisesRegex(RuntimeError, "first"):
            g.arguments({"MT_CORE_ARGS": bad}, "watchdog")
        for good in (
            "--watchdog-mode --no-update --profile x",
            "--no-update --watchdog-mode",
            "--profile x --watchdog-mode",
            "--profile=x --watchdog-mode",
        ):
            g.arguments({"MT_CORE_ARGS": good}, "watchdog")

    def test_archive_checksum(self):
        self.mock(g, "processes", return_value=[])
        self.mock(g, "pane", return_value="")

        def fixture(url, dest):
            with tarfile.open(dest, "w:xz") as tar:
                for name in ("MTCore", "BotClient/BotClient"):
                    archive_member(tar, name)

        self.mock(release, "download", side_effect=fixture)
        with redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "mismatch"):
                release.deploy(dict(self.opts, sha256="0" * 64))
            self.assertFalse(self.w.exe.exists())
            release.deploy(dict(self.opts, sha256=""))
        self.assertTrue(self.w.exe.exists())

    def test_separate_units(self):
        self.assertEqual(list(app.session_paths("watchdog").values()), [app.SESSION])
        pair = app.session_paths("duo")
        self.assertEqual(len(set(pair.values())), 2)
        for key, path in pair.items():
            unit = app.session_unit("ubuntu", key)
            self.assertIn(f"tmux -L moontrader-{key} ", unit)
            self.assertIn("OOMPolicy=continue", unit)
            self.assertIn("Restart=always", unit)
            self.assertIn(path.name, app.guardian_unit("ubuntu", "duo"))
        self.assertIn("tmux -L moontrader -f", app.session_unit("ubuntu"))

    def test_apt_waits_for_lists(self):
        self.mock(app, "open", create=True)
        self.mock(app.time, "sleep")
        self.mock(app.fcntl, "lockf", side_effect=[BlockingIOError, BlockingIOError, None])
        apt = self.mock(app, "apt")
        with redirect_stdout(io.StringIO()):
            app.apt_update()
        self.assertEqual(app.time.sleep.call_count, 2)
        apt.assert_called_once_with("update")


@unittest.skipUnless(LIVE_TESTS and shutil.which("cc"), "requires MT_ISOLATED_LINUX_TESTS=1 on isolated Linux with cc")
class ProcessRestart(Duo):
    process_test = True

    def launch(self, drop_mode=0):
        if g.processes():
            self.skipTest("Use an isolated machine without MTCore or BotClient processes")
        self.mock(g.health, "context", return_value=("watchdog", self.root / "logs"))
        self.w.exe.parent.mkdir(parents=True)
        subprocess.run(
            ["cc", f"-DDROP_MODE={drop_mode}", "-x", "c", "-", "-o", str(self.w.exe)],
            input=CORE.encode(),
            check=True,
        )
        self.start_session()
        self.cli("watchdog")
        old = g.read_state("watchdog")["running"]
        time.sleep(0.2)
        os.kill(old["pid"], signal.SIGUSR2)
        for _ in range(100):
            pids = g.processes("watchdog")
            if not self.w.alive(old) and pids and "--wait4pid" in g.command_line(pids[0]):
                self.addCleanup(self.kill, pids[0])
                return old, pids[0]
            time.sleep(0.05)
        self.fail("Stand-in did not restart itself")

    def kill(self, pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def test_successor_is_followed_and_stopped(self):
        old, pid = self.launch()
        self.assertIn(f"PID {pid}", self.w.step()[0])
        self.assertFalse(any("unmanaged" in event for event in self.w.step()))
        self.assertIn(f"managed PID {pid}", self.cli("watchdog", "--status"))
        with self.assertRaisesRegex(RuntimeError, "no console"):
            self.cli("watchdog", "--attach")
        self.cli("watchdog", "--stop")
        for _ in range(100):
            if not g.processes("watchdog"):
                break
            time.sleep(0.05)
        self.assertEqual(self.w.step(), ["INFO stopped by operator"])

    def test_successor_in_core_mode_raises_alarm_and_is_not_adopted(self):
        old, pid = self.launch(drop_mode=1)
        self.assertIn("TRADING CORE", self.w.step()[0])
        self.assertEqual(self.w.step(), [])
        self.assertNotEqual(g.read_state("watchdog")["running"]["pid"], pid)
        with self.assertRaisesRegex(RuntimeError, "Existing process"):
            self.cli("watchdog")


@unittest.skipUnless(shutil.which("tmux"), "requires tmux")
class SelfRestart(ProcessRestart):
    def start_session(self):
        self.mock(
            g, "TMUX", [shutil.which("tmux"), "-S", str(self.root / "socket"), "-f", "/dev/null"]
        )
        result = g.tmux(
            "new-session", "-d", "-s", "base", "/bin/sleep 50", check=False, key="watchdog"
        )
        if result.returncode and "Operation not permitted" in result.stderr:
            self.skipTest("Private tmux socket blocked by environment")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(g.tmux, "kill-server", check=False, key="watchdog")


if __name__ == "__main__":
    unittest.main()
