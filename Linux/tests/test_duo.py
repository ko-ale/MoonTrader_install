"""Tests for the Watchdog + Telegram Bot Monitor mode. No live accounts or services."""

import io
import json
import os
import pwd
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_install import LIVE_TESTS, Sandbox, archive_member
import guardian as g
import install as app
import release


class Duo(Sandbox):
    def setUp(self):
        super().setUp()
        self.opts["role"] = "duo"
        release.initialize(self.opts)
        self.w, self.m = [g.Guardian(role, "duo") for role in g.PAIR]
        self.mock(g, "META", self.root / "install.json")
        g.META.write_text(json.dumps(dict(role="duo", user=pwd.getpwuid(os.getuid()).pw_name)))

    def cli(self, *args):
        buf = io.StringIO()
        with (
            patch.object(sys, "argv", ["MoonTrader", *args]),
            patch.object(sys.stdin, "isatty", return_value=False),
            patch.object(os, "umask"),
            redirect_stdout(buf),
        ):
            g.main()
        return buf.getvalue()

    def start_session(self):
        children = {}

        def cleanup():
            for child in children.values():
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=3)

        self.addCleanup(cleanup)

        def transport(op, *args, check=True, key=None):
            rows = ""
            if op == "new-session":
                name = args[args.index("-s") + 1]
                self.assertIn(name, ("mt-watchdog", "mt-monitor"))
                self.assertTrue(name not in children or children[name].poll() is not None)
                command = shlex.split(args[-1])
                self.assertEqual(command[0], "exec")
                children[name] = subprocess.Popen(command[1:], cwd=args[args.index("-c") + 1])
            elif op == "send-keys":
                self.assertEqual((args[0], args[2]), ("-t", "C-c"))
                child = next(c for c in children.values() if "%" + str(c.pid) == args[1])
                child.send_signal(signal.SIGINT)
                child.wait(timeout=3)
            elif op == "list-panes":
                rows = "".join(
                    f"{name} %{c.pid} {c.pid}\n"
                    for name, c in children.items()
                    if c.poll() is None and name == g.session_name(key)
                )
            elif op == "display-message":
                rows = ""  # transport has no interactive console
            else:
                self.assertEqual(op, "list-sessions")
                rows = "base 50\n"
            return subprocess.CompletedProcess(args, 0, stdout=rows)

        self.mock(g, "tmux", side_effect=transport)


class PairConfig(Duo):
    def test_choice_and_defaults(self):
        with patch("builtins.input", return_value="4"), redirect_stdout(io.StringIO()):
            self.assertEqual(app.role(), "duo")
        self.assertEqual(self.w.args, ["--watchdog-mode", "--no-update"])
        self.assertEqual(self.m.args, [])
        self.assertEqual(self.w.exe.parent / "BotClient/BotClient", self.m.exe)
        self.assertEqual(release.probe(), dict(role="duo", binary=False, settings=True))
        self.assertFalse(any(g.state_file(k).exists() for k in (None, *g.PAIR)))

    def test_settings_update_preserves_both(self):
        text = self.settings.read_text().replace("--no-update", '--no-update --profile "Test One"')
        self.settings.write_text(text.replace("BOT_CLIENT_ARGS=''", "BOT_CLIENT_ARGS='--test'"))
        original = self.settings.read_bytes()
        release.initialize(self.opts)
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual(g.Guardian("watchdog", "duo").args[-2:], ["--profile", "Test One"])
        self.assertEqual(g.Guardian("monitor", "duo").args, ["--test"])
        self.assertEqual(release.probe()["role"], "duo")
        with self.assertRaises(RuntimeError):
            release.initialize(dict(self.opts, role="watchdog"))

    def test_no_core_fallback(self):
        for flag in ["--watchdog-mode", "--no-update"]:
            with self.assertRaises(RuntimeError):
                g.arguments({"MT_ROLE": "duo", "MT_CORE_ARGS": flag}, "watchdog")
            with self.assertRaises(RuntimeError):
                g.arguments({"MT_ROLE": "duo", "BOT_CLIENT_ARGS": flag}, "monitor")
        for args in [("core",), ("monitor", "--watch")]:
            with self.assertRaises(RuntimeError):
                self.cli(*args)
        for args in [(), ("--stop",), ("--attach",)]:
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.cli(*args)

    def test_guardian_uses_separate_states(self):
        self.mock(g, "processes", return_value=[])
        self.mock(g, "pane", return_value="")
        self.mock(g, "marker", return_value=True)
        self.mock(g, "server_pid", return_value="50")
        for guard in (self.w, self.m):
            rec = dict(boot=g.BOOT, role=guard.role, pid=991, start=14, since=1, server="50")
            g.save(
                dict(running=rec, restarts=[time.time()] * 3 if guard is self.w else []), guard.key
            )
            self.mock(guard, "start")
        self.assertIn("limit", self.w.step()[0])
        self.assertIn("RESTART", self.m.step()[0])
        self.w.start.assert_not_called()
        self.m.start.assert_called_once()
        self.assertEqual(len(g.read_state("monitor")["restarts"]), 1)
        state = g.read_state("watchdog")
        self.assertEqual(len(state["restarts"]), 3)
        self.assertEqual(state["running"]["pid"], 991)
        self.assertIn("limit", state["hold"][-1])
        new_guard = g.Guardian("watchdog", "duo")
        self.mock(new_guard, "start")
        self.assertEqual(new_guard.step(), [])  # persisted hold
        new_guard.start.assert_not_called()
        with patch.object(g.time, "time", return_value=time.time() + 601):
            self.assertIn("RESTART", new_guard.step()[0])
        new_guard.start.assert_called_once()
        self.assertEqual(len(g.read_state("watchdog")["restarts"]), 1)
        self.assertFalse(self.state.exists())

    def test_old_boot_and_manual_stop(self):
        self.mock(g, "processes", return_value=[])
        self.mock(g, "pane", return_value="")
        self.mock(g, "marker", side_effect=AssertionError)
        self.mock(g, "server_pid", return_value="50")
        self.mock(self.w, "start")
        self.mock(self.m, "start")
        g.save({"running": dict(boot="old", pid=10, role="watchdog", start=4, since=1, server="50")}, "watchdog")
        g.save({}, "monitor")
        self.assertEqual(self.m.step(), [])
        self.assertIn("reboot", self.w.step()[0])
        self.m.start.assert_not_called()
        self.w.start.assert_called_once()

    def test_occupied_role_blocks_update(self):
        self.mock(g, "processes", return_value=[])
        for key in g.PAIR:
            with patch.object(g, "pane", side_effect=lambda k, key=key: "51" if k == key else ""):
                with self.assertRaises(RuntimeError):
                    release.require_stopped()
            with patch.object(g, "pane", return_value=""), redirect_stdout(io.StringIO()):
                g.save({"running": {"pid": 1}}, key)
                with patch.object(g, "processes", return_value=[1]):
                    with self.assertRaises(RuntimeError):
                        release.require_stopped()
                self.assertIn("running", g.read_state(key))
                # Nothing is running: a stale record must not block the update or start later.
                release.require_stopped()
                self.assertNotIn("running", g.read_state(key))

    def test_foreign_process_blocks_only_its_role(self):
        self.mock(g, "processes", side_effect=lambda role=None: [] if role == "monitor" else [1111])
        self.mock(g, "pane", return_value="")
        self.mock(g, "server_pid", return_value="")
        with self.assertRaisesRegex(RuntimeError, "Existing process"):
            self.w.start({})
        with self.assertRaisesRegex(RuntimeError, "session service"):
            self.m.start({})

    def test_validate_both_binaries_before_swap(self):
        self.mock(g, "processes", return_value=[])
        self.mock(g, "pane", return_value="")
        self.m.exe.parent.mkdir(parents=True)
        self.w.exe.write_text("old")
        self.m.exe.write_text("old")
        local = self.m.exe.parent / "local-settings"
        local.write_text("fixture")

        def fixture(url, dest):
            with tarfile.open(dest, "w:xz") as tar:
                for name in names:
                    archive_member(tar, name)

        self.mock(release, "download", side_effect=fixture)
        for names in [("MTCore",), ("BotClient/BotClient",)]:
            with self.assertRaisesRegex(RuntimeError, "Missing"):
                release.deploy(self.opts)
            self.assertEqual(self.w.exe.read_text(), "old")
            self.assertEqual(self.m.exe.read_text(), "old")
        names = ("MTCore", "BotClient/BotClient")
        with redirect_stdout(io.StringIO()):
            release.deploy(self.opts)
        self.assertTrue(release.probe()["binary"])
        self.assertEqual(local.read_text(), "fixture")
        self.assertTrue(all(os.access(x.exe, os.X_OK) for x in (self.w, self.m)))

    def test_role_specific_alerts_even_if_first_fails(self):
        self.mock(self.w, "step", side_effect=ValueError("private"))
        self.mock(self.m, "step", return_value=["WARN PROCESS_STOPPED"])
        notices = g.Notices(dict(TG_API_TOKEN="1:fixture", TG_CHAT_ID="17"))
        notices._dispatch = notices._send
        send = self.mock(g, "deliver", return_value=(True, 0))
        failed = set()
        output = io.StringIO()
        with redirect_stdout(output):
            for _ in range(2):
                g.watch_cycle([self.w, self.m], failed, notices)
        self.assertEqual(failed, {"watchdog"})
        self.assertIn("WARN Guardian check failed / Watchdog", output.getvalue())
        self.assertIn("WARN PROCESS_STOPPED / Telegram Bot Monitor", output.getvalue())
        self.assertNotIn("private", output.getvalue())
        send.assert_called_once_with(
            "1:fixture", "17",
            "MoonTrader\n🔴 Guardian cannot check Watchdog\n🔴 BotClient paused",
        )


@unittest.skipUnless(
    LIVE_TESTS and shutil.which("cc"),
    "requires MT_ISOLATED_LINUX_TESTS=1 on isolated Linux with cc",
)
class ProcessPair(Duo):
    """Real processes and /proc with a test double for the tmux transport."""

    process_test = True

    def setUp(self):
        super().setUp()
        if g.processes():
            self.skipTest("Use an isolated machine without MTCore or BotClient processes")
        self.mock(g.health, "context", return_value=("watchdog", self.root / "logs"))
        self.m.exe.parent.mkdir(parents=True)
        subprocess.run(
            ["cc", "-x", "c", "-", "-o", str(self.w.exe)],
            input=b"#include <unistd.h>\nint main(void){alarm(45);for(;;)pause();}\n",
            check=True,
        )
        shutil.copy2(self.w.exe, self.m.exe)
        self.start_session()

    def wait_exit(self, key):
        for _ in range(100):
            if not g.pane(key):
                return
            time.sleep(0.02)
        self.fail("Process is still running")

    def test_boot_with_both_roles_and_live_guardian_update(self):
        for key in g.PAIR:
            rec = dict(pid=992, boot="previous", role=key, since=1, start=10, server="50")
            g.save({"running": rec}, key)
        for guard in (self.w, self.m):
            self.assertIn("reboot", guard.step()[0])
        before = self.cli("--status")
        self.assertEqual(before.count("managed PID"), 2)
        self.assertNotIn("conflict", before)
        original = self.settings.read_bytes()
        release.initialize(self.opts)
        for key in g.PAIR:
            renewed = g.Guardian(key, "duo")
            self.assertTrue(renewed.matches(g.read_state(key)["running"]))
            self.assertFalse(any("unmanaged" in event for event in renewed.step()))
        self.assertEqual(before, self.cli("--status"))
        self.assertEqual(original, self.settings.read_bytes())
        for key in g.PAIR:
            self.cli(key, "--stop")
            self.wait_exit(key)

    def test_watchdog_first(self):
        self.roundtrip(self.w, self.m)

    def test_bot_first(self):
        self.roundtrip(self.m, self.w)

    def roundtrip(self, first, second):
        self.cli(first.role)
        pid = int(g.pane(first.key))
        self.cli(second.role)
        self.assertEqual(g.pane(first.key), str(pid))
        self.assertEqual(self.cli("--status").count("managed PID"), 2)
        for guard in (first, second):
            with (
                patch.object(sys, "argv", ["MoonTrader", guard.role, "--attach"]),
                patch.object(sys.stdin, "isatty", return_value=True),
                patch.object(os, "umask"),
                patch.object(g.os, "execv") as attach,
            ):
                g.main()
            attach.assert_called_once_with(
                g.TMUX[0], g.server(guard.key) + ["attach-session", "-t", "=mt-" + guard.role]
            )
            rec = g.read_state(guard.key)["running"]
            self.assertTrue(guard.matches(rec))
            proc = Path("/proc") / str(rec["pid"])
            self.assertTrue((proc / "cwd").samefile(guard.exe.parent))
            self.assertEqual(
                (proc / "cmdline").read_bytes().split(b"\0")[1:-1],
                [arg.encode() for arg in guard.args],
            )
            self.assertFalse(any("unmanaged" in event for event in guard.step()))
            with self.assertRaisesRegex(RuntimeError, "Existing process"):
                self.cli(guard.role)
        self.cli(second.role, "--stop")
        self.wait_exit(second.key)
        self.assertEqual(g.pane(first.key), str(pid))
        self.assertEqual(second.step(), ["INFO stopped by operator"])
        self.assertEqual(second.step(), [])
        self.assertIn("stopped", self.cli(second.role, "--status"))
        with self.assertRaises(RuntimeError):
            release.require_stopped()
        self.cli(first.role, "--stop")
        self.wait_exit(first.key)
        release.require_stopped()

    def test_recover_only_armed_partner(self):
        self.cli("watchdog")
        self.cli("monitor")
        wd = g.read_state("watchdog")["running"]
        old = g.read_state("monitor")["running"]
        self.assertTrue(self.m.matches(old))
        os.kill(old["pid"], signal.SIGTERM)
        self.wait_exit("monitor")
        with patch.object(g, "marker", return_value=True):
            self.assertIn("RESTART", self.m.step()[0])
        new = g.read_state("monitor")["running"]
        self.assertNotEqual(old["pid"], new["pid"])
        self.assertTrue(self.w.matches(wd))
        self.assertTrue(self.m.matches(new))
        os.kill(new["pid"], signal.SIGKILL)
        self.wait_exit("monitor")
        with patch.object(g, "marker", return_value=False):
            self.assertIn("RESTART", self.m.step()[0])
        self.assertTrue(self.w.matches(wd))
        self.assertTrue(self.m.matches(g.read_state("monitor")["running"]))
        self.cli("monitor", "--stop")
        self.wait_exit("monitor")
        self.assertEqual(self.m.step(), ["INFO stopped by operator"])
        self.assertFalse(g.pane("monitor"))
        self.cli("watchdog", "--stop")
        self.wait_exit("watchdog")


@unittest.skipUnless(shutil.which("tmux"), "requires tmux")
class TmuxPair(ProcessPair):
    """Repeat the process tests against a private tmux server on a test VM."""

    def start_session(self):
        self.mock(
            g, "TMUX", [shutil.which("tmux"), "-S", str(self.root / "socket"), "-f", "/dev/null"]
        )
        for key in g.PAIR:
            self.start_server(key)

    def start_server(self, key):
        result = g.tmux("new-session", "-d", "-s", "base", "/bin/sleep 50", check=False, key=key)
        if result.returncode and "Operation not permitted" in result.stderr:
            self.skipTest("Private tmux socket blocked by environment")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(g.tmux, "kill-server", check=False, key=key)

    def test_lost_tmux_server_affects_one_role(self):
        for key in g.PAIR:
            self.cli(key)
        records = {key: g.read_state(key)["running"] for key in g.PAIR}
        g.tmux("kill-server", key="monitor")
        self.wait_exit("monitor")
        self.assertEqual(self.m.step(), [])  # postponed, the record is kept
        self.assertTrue(self.w.matches(records["watchdog"]))
        self.start_server("monitor")
        self.assertIn("RESTART", self.m.step()[0])
        self.assertTrue(self.m.matches(g.read_state("monitor")["running"]))
        self.assertEqual(records["watchdog"], g.read_state("watchdog")["running"])
        for key in g.PAIR:
            self.cli(key, "--stop")
            self.wait_exit(key)

    def test_extra_pane_keeps_control(self):
        self.cli("watchdog")
        rec = g.read_state("watchdog")["running"]
        g.tmux("split-window", "-d", "-t", "=mt-watchdog:", "sleep 40", key="watchdog")
        self.assertEqual(len(g.panes("watchdog")), 2)
        self.assertTrue(self.w.matches(rec))
        self.assertFalse(any("unmanaged" in event for event in self.w.step()))
        self.cli("watchdog", "--stop")
        for _ in range(100):
            if not self.w.alive(rec):
                return
            time.sleep(0.02)
        self.fail("Process is still running")
