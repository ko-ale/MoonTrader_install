"""Offline installer tests. No root commands, services or network."""

import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import call, patch

import sys
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "legacy"), str(HERE.parent)]
import manifest

# The module reads the Linux boot ID at import. Simulate it even on Linux.
with patch.object(Path, "read_text", return_value="offline-test-boot"):
    import guardian as g
import install as app
import release
import security as sec


LIVE_TESTS = sys.platform == "linux" and os.environ.get("MT_ISOLATED_LINUX_TESTS") == "1"
# Only the declared header is needed for the unpacker's machine validation.
# The resulting fixtures contain no program or instructions.
ELF_HEADER = b"\x7fELF\x02\x01" + bytes(12) + (62).to_bytes(2, "little")


def archive_member(tar, name):
    item = tarfile.TarInfo(name)
    item.size = len(ELF_HEADER)
    tar.addfile(item, io.BytesIO(ELF_HEADER))


class Sandbox(unittest.TestCase):
    process_test = False

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        home = Path(d.name).resolve()
        self.root = home
        self.data = home / "MTGuardian"
        self.data.mkdir()
        self.settings = self.data / "MTGuardian.settings"
        self.state = self.data / "state"
        self.mock(release.platform, "machine", return_value="x86_64")
        self.mock(sec, "BOOT_REVERT", home / "mt-revert-boot.service")
        self.mock(sec, "MAIN", home / "sshd_config")
        self.mock(sec, "UFW", [home / "fw.rules"])
        self.mock(sec, "run", side_effect=AssertionError("unexpected administrative command"))
        self.mock(g.urllib.request, "build_opener", side_effect=AssertionError("unexpected network operation"))
        if not self.process_test:
            self.mock(g.health, "identity", side_effect=ProcessLookupError)
            self.mock(g, "command_line", side_effect=ProcessLookupError)
            self.mock(g, "processes", return_value=[])
            self.mock(g, "tmux", side_effect=AssertionError("unexpected tmux call"))
        self.mock(g, "HOME", home)
        self.mock(g, "DATA", self.data)
        self.mock(g, "SETTINGS", self.settings)
        self.mock(g, "STATE", self.state)
        self.mock(sec, "JAIL", home / "custom.local")
        self.mock(sec, "OLD", home / "jail.local")
        self.mock(sec, "BACKUPS", home / "backups")
        self.mock(sec, "DROP", home / "drop.conf")
        self.s = sec.Session("ubuntu", "192.0.2.1", 51234, "192.0.2.2", 22, "SHA256:key")
        self.opts = dict(role="watchdog", name="user's test", token="", chat="")

    def mock(self, obj, name, *args, **kwargs):
        p = patch.object(obj, name, *args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()


class Security(Sandbox):
    def test_known_bad(self):
        self.assertEqual(
            sec.repair_old(sec.BROKEN),
            "[sshd]\nport = ssh\nfindtime = 3600\nmaxretry = 3\nbantime = 86400\n",
        )

    def test_custom_commas(self):
        text = "[sshd]\nignoreip = 192.0.2.1,\n 192.0.2.2\n"
        self.assertEqual(sec.repair_old(text), text)
        with self.assertRaises(RuntimeError):
            sec.repair_old(sec.BROKEN + "\n[app]\nport=80")

    def test_bad_config_no_restart(self):
        sec.OLD.write_text(sec.BROKEN)
        self.mock(sec, "active", return_value=True)

        def fail(*args, **kw):
            if args[0] == "fail2ban-client":
                raise subprocess.CalledProcessError(1, args)
            return "enabled"

        run = self.mock(sec, "run", side_effect=fail)
        with self.assertRaises(subprocess.CalledProcessError):
            sec.fail2ban(2222, "192.0.2.1")
        self.assertEqual(sec.OLD.read_text(), sec.BROKEN)
        self.assertFalse(sec.JAIL.exists())
        self.assertNotIn(call("systemctl", "restart", "fail2ban"), run.call_args_list)

    def test_fail2ban_custom_port(self):
        self.mock(sec, "active", return_value=True)
        self.mock(sec, "run", return_value="enabled")
        self.mock(sec, "check_jail")
        sec.fail2ban(2222, "192.0.2.1")
        self.assertIn("port = 2222\n", sec.JAIL.read_text())
        self.assertIn("backend = systemd", sec.JAIL.read_text())

    def test_root_restrictions(self):
        for policy in ("no", "forced-commands-only", "without-password", "yes"):
            with patch.object(
                self.s, "effective", return_value=["port 22", "permitrootlogin " + policy]
            ):
                self.assertIn(
                    "PermitRootLogin " + ("prohibit-password" if policy == "yes" else policy),
                    sec.ssh_config(self.s, 2222),
                )

    def test_keys(self):
        keydir = self.root / ".ssh"
        keydir.mkdir()
        path = keydir / "authorized_keys"
        entry = type("User", (), {"pw_dir": str(self.root), "pw_uid": os.getuid()})
        self.mock(sec.pwd, "getpwnam", return_value=entry)
        self.mock(sec, "run", return_value="256 SHA256:key example (ED25519)")
        lines = ["pubkeyauthentication yes", "authorizedkeysfile .ssh/authorized_keys"]
        with self.assertRaises(RuntimeError):
            self.s.check_key(lines)
        path.write_text("fixture")
        path.chmod(0o600)
        self.s.check_key(lines)
        self.s.fingerprint = "SHA256:other"
        with self.assertRaises(RuntimeError):
            self.s.check_key(lines)
        self.s.fingerprint = "SHA256:key"
        path.chmod(0o666)
        with self.assertRaises(RuntimeError):
            self.s.check_key(lines)

    def test_input(self):
        with patch("builtins.input", side_effect=["0", "65536", "-2", "22; id", "2222"]):
            self.assertEqual(app.pick_port(self.s), 2222)
        with patch("builtins.input", return_value=""):
            self.assertEqual(app.pick_port(self.s), 22)

    def test_ssh_config_safety(self):
        self.mock(self.s, "effective", return_value=["port 22", "port 2222", "permitrootlogin no"])
        with self.assertRaises(RuntimeError):
            sec.ssh_config(self.s, 22)

    def test_restore(self):
        sec.DROP.write_text("preserved")
        sec.DROP.chmod(0o640)
        d = sec.backup([sec.DROP, sec.JAIL])
        sec.atomic(sec.DROP, "modified")
        sec.atomic(sec.JAIL, "new")
        sec.restore(d, [sec.DROP, sec.JAIL])
        self.assertEqual(sec.DROP.read_text(), "preserved")
        self.assertEqual(sec.DROP.stat().st_mode & 0o777, 0o640)
        self.assertFalse(sec.JAIL.exists())

    def test_no_root(self):
        self.mock(app.os, "geteuid", return_value=1000)
        with self.assertRaises(RuntimeError):
            app.main()

    def test_bootstrap(self):
        self.assertTrue(manifest.check())
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.root)}
        subprocess.run(["bash", "-n", manifest.SCRIPT], check=True, env=env)
        r = subprocess.run(
            ["bash", manifest.SCRIPT], capture_output=True, stdin=subprocess.DEVNULL,
            timeout=5, cwd=self.root, env=env,
        )
        self.assertEqual(r.returncode, 2)  # a role must be selected explicitly


class Settings(Sandbox):
    def test_no_source(self):
        p = self.root / "executed"
        data = g.parse_settings(f"MT_CORE_ARGS='--profile \"$(touch {p})\"'")
        self.assertEqual(g.arguments(data, "core"), ["--profile", "$(touch " + str(p) + ")"])
        self.assertFalse(p.exists())
        for s in ("source .env", "A=a\nA=b", "echo hello"):
            with self.assertRaises(RuntimeError):
                g.parse_settings(s)

    def test_custom_args_preserved(self):
        original = "MT_CORE_ARGS='--watchdog-mode --profile \"Profile One\" --no-update '\nMT_CORE_DIR=/opt/test\n"
        self.settings.write_text(original)
        release.initialize(self.opts)
        self.assertEqual(self.settings.read_text(), original)
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            g.Guardian("watchdog").args,
            ["--watchdog-mode", "--profile", "Profile One", "--no-update"],
        )

    def test_fresh_roles(self):
        for role, args, exe in [
            ("core", ["--no-update"], "MTCore"),
            ("watchdog", ["--watchdog-mode", "--no-update"], "MTCore"),
            ("monitor", [], "BotClient/BotClient"),
        ]:
            release.initialize(dict(self.opts, role=role))
            guard = g.Guardian(role)
            self.assertEqual(guard.args, args)
            self.assertEqual(guard.exe, self.root / "moontrader" / exe)
            self.assertEqual(guard.settings["MT_CORE_SERVER_NAME"], self.opts["name"])
            self.assertEqual(release.probe()["role"], role)
            self.settings.unlink()

    def test_role_conflict(self):
        for role, args in [("core", "--watchdog-mode"), ("watchdog", "--no-update")]:
            with self.assertRaises(RuntimeError):
                g.arguments(dict(MT_CORE_ARGS=args), role)

    def test_telegram_failure_does_not_log_credentials(self):
        token = "123:fixture"
        opener = self.mock(g.urllib.request, "build_opener", side_effect=ValueError(token))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(g.deliver(token, "1", "fixture"), (False, 0))
        opener.assert_called_once()
        self.assertNotIn(token, out.getvalue())

    def test_update_keeps_role(self):
        for role in g.ROLES:
            meta = {"user": "ubuntu", "role": role, "guardian": True}
            with (
                patch.object(app, "read_meta", return_value=meta),
                patch.object(
                    app, "operator", return_value='{"role":"' + role + '","settings":true}'
                ),
                patch.object(app.pwd, "getpwnam", return_value=True),
                patch.object(app, "processes", return_value=[123]),
                patch("builtins.input", side_effect=AssertionError),
            ):
                result, opts = app.plan(self.s, 3)
                self.assertEqual(result, meta)
                self.assertEqual(opts, {"role": role, "action": "settings"})
                with self.assertRaises(RuntimeError):
                    app.plan(self.s, 5)


class Archive(Sandbox):
    def archive(self, name, kind=tarfile.REGTYPE):
        p = self.root / "fixture.tar.xz"
        with tarfile.open(p, "w:xz") as tar:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.mode = 0o644
            data = ELF_HEADER
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        return p

    def test_path_escape(self):
        for path, kind in [
            ("../escape", tarfile.REGTYPE),
            ("/tmp/escape", tarfile.REGTYPE),
            ("MTCore", tarfile.SYMTYPE),
            ("MTCore", tarfile.LNKTYPE),
        ]:
            with self.assertRaises(RuntimeError):
                release.unpack(self.archive(path, kind), self.root, "core")

    def test_monitor_permissions(self):
        release.unpack(self.archive("./BotClient/BotClient"), self.root, "monitor")
        self.assertTrue(os.access(self.root / "BotClient/BotClient", os.X_OK))

    def test_keep_local_files(self):
        old = self.root / "old"
        new = self.root / "new"
        old.mkdir()
        new.mkdir()
        (old / "settings").write_text("private")
        (old / "MTCore").write_text("old")
        (new / "MTCore").write_text("new")
        release.preserve(old, new)
        self.assertEqual((new / "MTCore").read_text(), "new")
        self.assertEqual((new / "settings").read_text(), "private")


class Supervisor(Sandbox):
    def setUp(self):
        super().setUp()
        release.initialize(self.opts)
        self.guard = g.Guardian("watchdog")
        self.mock(g, "processes", return_value=[])
        self.mock(g, "pane", return_value="")
        self.host = self.mock(g, "server_pid", return_value="50")
        self.mark = self.mock(g, "marker", return_value=True)
        self.start = self.mock(self.guard, "start")
        self.record = dict(pid=123, boot=g.BOOT, start=17, since=10, role="watchdog", server="50")
        g.save({"running": self.record})

    def test_restart_once(self):
        self.guard.step()
        self.guard.step()
        self.start.assert_called_once()

    def test_no_marker(self):
        self.settings.unlink()
        release.initialize(dict(self.opts, role="core"))
        guard = g.Guardian("core")
        start = self.mock(guard, "start")
        self.mark.return_value = False
        rec = dict(self.record, role="core")
        g.save({"running": rec})
        with redirect_stdout(io.StringIO()):
            self.assertIn("no saved default profile", guard.step()[0])
            self.assertEqual(guard.step(), [])
            start.assert_not_called()
            self.assertEqual(g.read_state()["running"], rec)
            profile = Path(guard.settings["MT_DEFAULT_PROFILE_CONFIG"])
            profile.parent.mkdir(parents=True)
            profile.write_text("test")
            self.assertIn("UNMARKED_EXIT", guard.step()[0])
        start.assert_called_once_with(g.read_state(), auto=True, no_update=True)

    def test_manual_stop(self):
        self.mock(self.guard, "matches", return_value=True)
        self.mock(self.guard, "alive", return_value=True)
        self.mock(g, "panes", return_value=[("%1", "123")])
        self.mock(g, "tmux")
        with redirect_stdout(io.StringIO()):
            self.guard.stop(g.read_state())
        self.assertEqual(self.guard.step(), [])
        self.guard.alive.return_value = False
        self.guard.step()
        self.assertNotIn("running", g.read_state())
        self.guard.step()
        self.start.assert_not_called()

    def test_limit(self):
        now = g.time.time()
        g.save(dict(g.read_state(), restarts=[now, now, now]))
        self.guard.step()
        self.start.assert_not_called()
        self.assertEqual(g.allowed([now - 601, now], now), [now])

    def test_conflict(self):
        g.processes.return_value = [111, 222]
        self.assertIn("WARN", self.guard.step()[0])
        self.assertEqual(self.guard.step(), [])
        self.start.assert_not_called()

    def test_reboot_armed_only(self):
        g.save({"running": dict(self.record, boot="previous")})
        self.guard.step()
        self.start.assert_called_once()
        self.mark.assert_not_called()
        g.save({})
        self.guard.step()
        self.start.assert_called_once()

    def test_occupied_pane(self):
        # The exited process is still in its pane.
        g.pane.return_value = "123"
        self.guard.step()
        self.start.assert_not_called()
        self.assertIn("running", g.read_state())
        # Only an extra pane of the operator is left. It is renamed, never closed.
        g.pane.return_value = "99"
        tmux = self.mock(g, "tmux")
        self.guard.step()
        self.assertEqual([c.args[0] for c in tmux.call_args_list], ["rename-session"])
        self.start.assert_called_once()


class Additional(Sandbox):
    def test_explicit_port(self):
        old = "#Port 22\n  Port 22 # existing\n"
        self.assertEqual(sec.explicit_port(old, 22, 2222), "#Port 22\n  Port 2222 # existing\n")
        with self.assertRaises(RuntimeError):
            sec.explicit_port("Port 22\nPort 22\n", 22, 2222)

    def test_reject_stale_confirmation(self):
        sec.atomic(
            self.root / "pending",
            '{"user":"ubuntu","port":22,"after":100,"from":["192.0.2.1",50000],"udp":4242}',
        )
        self.mock(sec, "session", return_value=self.s)
        self.mock(sec, "verify_ssh")
        self.mock(sec, "fw_ok", return_value=True)
        self.mock(sec, "disarm")
        self.mock(sec, "fail2ban")
        self.s.login_start = 99
        with self.assertRaises(RuntimeError):
            sec.confirm(self.root)
        self.assertFalse((self.root / "confirmed").exists())
        self.s.login_start = 112
        sec.confirm(self.root)
        self.assertTrue((self.root / "confirmed").exists())
        self.assertFalse((self.root / "pending").exists())
        sec.disarm.assert_called_once_with(self.root)
        sec.fail2ban.assert_called_once_with(22, "192.0.2.1")

    def test_key_auth_precedes_changes(self):
        self.mock(app.os, "geteuid", return_value=0)
        self.mock(app, "menu", return_value=1)
        self.mock(sec, "session", side_effect=RuntimeError("login failed"))
        update = self.mock(app, "maintenance")
        with (
            patch.object(app.Path, "exists", return_value=True),
            patch.dict(os.environ),
            patch.object(os, "umask"),
            self.assertRaisesRegex(RuntimeError, "login failed"),
        ):
            app.main()
        update.assert_not_called()

    def test_restricted_firewall(self):
        self.mock(sec, "ssh_config", return_value="policy")
        self.mock(sec, "MAIN", self.settings)
        self.settings.write_text("")
        self.mock(
            sec,
            "run",
            return_value="Status: active\nDefault: deny (incoming), allow (outgoing)\nOpenSSH ALLOW IN 192.0.2.1",
        )
        with self.assertRaisesRegex(RuntimeError, "source-restricted"):
            sec.harden(self.s, 22, 4242, "confirm")
        self.assertFalse(sec.BACKUPS.exists())

    def test_failed_download_can_retry(self):
        self.mock(release, "deploy", side_effect=RuntimeError("offline"))
        old = os.umask(0o077)
        try:
            with self.assertRaises(RuntimeError):
                release.main(dict(self.opts, action="binary"))
            self.assertFalse(self.settings.exists())
            release.initialize(self.opts)
            original = self.settings.read_bytes()
            with self.assertRaises(RuntimeError):
                release.main(dict(self.opts, action="binary"))
            self.assertEqual(original, self.settings.read_bytes())
        finally:
            os.umask(old)

    def test_legacy_monitor(self):
        (self.root / "MoonTrader/BotClient").mkdir(parents=True)
        exe = self.root / "MoonTrader/BotClient/BotClient"
        exe.touch()
        # Simulate the case-sensitive Linux filesystem on a case-insensitive host.
        lower = self.root / "moontrader"
        if lower.exists() and lower.samefile(self.root / "MoonTrader"):
            exists = Path.exists
            self.mock(Path, "exists", autospec=True,
                      side_effect=lambda p: p != lower and exists(p))
        self.assertTrue(release.probe()["binary"])
        release.initialize(dict(self.opts, role="monitor"))
        self.assertEqual(g.Guardian("monitor").exe, exe)

    def test_real_marker_age_and_type(self):
        target = self.root / "marker"
        with patch.object(g, "Path", return_value=target):
            record = {"pid": 1, "since": 0}
            self.assertFalse(g.marker(record))
            target.touch()
            self.assertTrue(g.marker(record))
            record["since"] = target.stat().st_mtime + 1
            self.assertFalse(g.marker(record))
            target.unlink()
            target.symlink_to(self.root / "old")
            self.assertFalse(g.marker(record))

    def test_no_autostart_missing_profile(self):
        release.initialize(dict(self.opts, role="core"))
        guard = g.Guardian("core")
        guard.exe.parent.mkdir()
        guard.exe.touch(mode=0o700)
        self.mock(g, "processes", return_value=[])
        self.mock(g, "pane", return_value="")
        self.mock(g, "server_pid", return_value="50")
        self.mock(g, "tmux")
        with self.assertRaisesRegex(RuntimeError, "Missing default"):
            guard.start({}, auto=True)
        g.tmux.assert_not_called()
