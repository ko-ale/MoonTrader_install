"""Exercise the actual Bash entry point without changing the host or using a network."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"
sys.path.insert(0, str(ROOT))
if sys.platform == "linux":
    import guardian as g
else:
    with patch.object(Path, "read_text", return_value="offline-test-boot"):
        import guardian as g


class Bash(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def shell(self, body, data="", ok=True):
        proc = subprocess.run(
            ["bash", "-c", 'source "$1"\nset -o pipefail\nclear(){ :; }\n' + body, "_", SCRIPT],
            cwd=self.root, input=data, capture_output=True, text=True, timeout=10,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
        )
        self.assertEqual(proc.returncode == 0, ok, (proc.stdout, proc.stderr))
        return proc.stdout

    def test_legacy_roles_and_new_settings(self):
        for role in ["core", "watchdog", "monitor", "duo"]:
            s = self.shell("MT_MODE=" + role + """
                setup_automatic
                [[ $SETUP_MT_GUARDIAN == 1 && $SETUP_FAIL2BAN == 1 ]] || exit 1
                DEFAULT_USER_DIRECTORY=$PWD
                G_SERVER_NAME="Owner's test"
                write_settings
            """)
            config = g.parse_settings(s)
            self.assertEqual(config["MT_ROLE"], role)
            self.assertEqual(config["MT_CORE_SERVER_NAME"], "Owner's test")
            self.assertEqual(config["MT_CORE_ARGS"], {
                "core": "--no-update ", "watchdog": "--watchdog-mode --no-update ",
                "duo": "--watchdog-mode --no-update ", "monitor": "",
            }[role])
            if role in ("duo", "monitor"):
                self.assertEqual(g.arguments(config, "monitor"), [])
                self.assertEqual(g.binary(config, "monitor"), self.root/"moontrader/BotClient/BotClient")

    def test_explicit_mode_required(self):
        for flags in ("", "--automatic", "--repair-fail2ban", "--update-guardian", "--core-setup --duo-setup"):
            self.shell("main " + flags, ok=False)
        help_text = self.shell("main --help")
        self.assertIn("--duo-setup", help_text)
        self.assertIn("--core-setup", help_text)

    def test_no_host_setup(self):
        src = SCRIPT.read_text()
        for word in ["iptables -F", "ufw enable", "sshd_config", "apt upgrade", "apt autoremove",
                     "install.py", "security.py", "release.py", "rm -rf ~/snap"]:
            self.assertNotIn(word, src)
        self.assertLess(src.index('fetch_archive "$SETUP_MT_LINK"'), src.index("    enable_swap ||"))

    def test_cdn_and_wget(self):
        for arch, name in [("AMD64", "x86_64"), ("ARM", "arm64")]:
            result = self.shell("""
                MT_WORK=$PWD
                wget(){ echo "${!#}" > called; touch MoonTrader.tar.xz; }
                fetch_archive "$(get_mt_link """+arch+""")" >/dev/null
                cat called
            """)
            self.assertEqual(result.strip(), f"https://cdn3.moontrader.com/beta/linux-{name}/MoonTrader-linux-{name}.tar.xz")
        self.shell('wget(){ return 8; }; MT_WORK=$PWD; fetch_archive https://test.invalid/', ok=False)

    def test_existing_data_and_failed_process_check(self):
        # Rebase the Linux system paths onto the test fixture, away from live
        # home directories and possible network automounts.
        fresh = SCRIPT.read_text().split("fresh_host() {", 1)[1].split("\n}", 1)[0]
        fresh = fresh.replace("/root/", '"$PWD/root"/').replace("/home/", '"$PWD/home"/')
        fresh = fresh.replace("/usr/bin/MoonTrader", '"$PWD/local-launcher"')
        check = "fresh_host() {" + fresh + "\n}\n" + """
            MT_SYSTEMD=$PWD/unit MT_COMMAND=$PWD/cmd MT_LIB=$PWD/lib MT_ETC=$PWD/etc
            DEFAULT_USER=$(id -un)
            DEFAULT_USER_DIRECTORY=$PWD
            pgrep(){ return 1; }
            fresh_host
        """
        # A fresh host has neither a running app nor existing data.
        self.shell(check)
        self.shell(check.replace("pgrep(){ return 1; }", "pgrep(){ return 2; }"), ok=False)
        self.shell(check.replace("pgrep(){ return 1; }", "pgrep(){ return 0; }"), ok=False)
        d = self.root/"MTGuardian"
        d.mkdir(mode=0o700)
        (d/".guardian.lock").touch(mode=0o600)
        self.shell(check, ok=False)
        (d/"MTGuardian.settings").write_text("unchanged")
        self.shell(check, ok=False)
        self.assertEqual((d/"MTGuardian.settings").read_text(), "unchanged")

    @unittest.skipUnless(sys.platform == "linux", "Requires GNU tar")
    def test_extract_needs_both_programs_and_correct_arch(self):
        src = self.root/"source"
        src.mkdir()
        (src/"BotClient").mkdir()
        binary = b"\x7fELF\x02\x01"+bytes(12)+b"\xb7\x00"
        (src/"BotClient/BotClient").write_bytes(binary)
        self.shell("tar -cJf archive -C source .; CPU_ARCH=ARM MT_MODE=duo; unpack_archive archive bad", ok=False)
        (src/"MTCore").write_bytes(binary)
        self.shell("tar -cJf archive -C source .; CPU_ARCH=ARM MT_MODE=duo; unpack_archive archive good")
        self.assertTrue(os.access(self.root/"good/BotClient/BotClient", os.X_OK))
        self.shell("CPU_ARCH=AMD64 MT_MODE=core; unpack_archive archive wrong", ok=False)
        (src/"link").symlink_to("MTCore")
        self.shell("tar -cJf archive -C source .; CPU_ARCH=ARM MT_MODE=duo; unpack_archive archive links", ok=False)

    def test_port(self):
        self.assertEqual(self.shell("SSH_CONNECTION='::1 50000 ::1 3222'; ssh_port").strip(), "3222")
        self.shell("SSH_CONNECTION='::1 22 ::1 65536'; ssh_port", ok=False)

    def test_jail_repair_and_rollback(self):
        d = self.root/"jail.d"
        d.mkdir()
        old = self.root/"jail.local"
        drop = d/"99-moontrader.local"
        broken = "[sshd],\nport = ssh,\nfindtime = 3600,\nmaxretry = 3,\nbantime = 86400\n"
        old.write_text(broken)
        managed = "# Managed by MoonTrader_install\n[sshd]\nignoreip = 192.0.2.1\n"
        drop.write_text(managed)
        stubs = """
            MT_FAIL2BAN=$PWD
            systemctl(){ return 0; }
            fail2ban-client(){
                case "$*" in
                    -t|"status sshd") return 0 ;;
                    *maxretry) echo 3 ;;
                    *findtime) echo 3600 ;;
                    *bantime) echo 86400 ;;
                    *actions) echo "first, second" ;;
                    *"second port") echo 3222 ;;
                    *) return 1 ;;
                esac
            }
        """
        self.shell(stubs+"fail2ban-client(){ return 1; }; configure_fail2ban 3222", ok=False)
        self.assertEqual(old.read_text(), broken)
        self.assertEqual(drop.read_text(), managed)
        self.shell(stubs+"configure_fail2ban 3222")
        self.assertNotIn(",", old.read_text())
        self.assertIn("port = 3222", drop.read_text())
        self.assertIn("ignoreip = 192.0.2.1", drop.read_text())
        old.write_text("[sshd],\n# custom\n")
        self.shell(stubs+"configure_fail2ban 3222", ok=False)
        self.assertEqual(old.read_text(), "[sshd],\n# custom\n")

    def test_service_isolation(self):
        text = self.shell("""
            DEFAULT_USER=ubuntu
            session_unit -watchdog
            session_unit -monitor
            guardian_unit moontrader-session-watchdog.service moontrader-session-monitor.service
        """)
        for key in ["monitor", "watchdog"]:
            self.assertIn("tmux -L moontrader-"+key+" -f", text)
        self.assertIn("guardian.py --watch", text)
        self.assertNotIn("PartOf=", text)

    def test_single_bot_no_marker_stop_and_limit(self):
        settings = self.root/"MTGuardian.settings"
        settings.write_text(self.shell('DEFAULT_USER_DIRECTORY=$PWD MT_MODE=monitor; write_settings'))
        with patch.object(g,"SETTINGS",settings), patch.object(g,"STATE",self.root/"state"), \
             patch.object(g,"processes",return_value=[]), patch.object(g,"pane",return_value=""), \
             patch.object(g,"marker",return_value=False), patch.object(g,"server_pid",return_value="10"):
            bot = g.Guardian("monitor")
            self.assertEqual(bot.args, [])
            self.assertEqual(bot.step(), [])
            rec = dict(pid=2**23, boot=g.BOOT, server="10", role="monitor", start=1)
            with patch.object(bot, "start") as launch:
                for _ in range(3):
                    g.save(dict(g.read_state(),running=rec))
                    self.assertIn("RESTART",bot.step()[0])
                g.save(dict(g.read_state(),running=rec))
                self.assertIn("limit",bot.step()[0])
                g.save({"running":dict(rec,stopping=1)})
                self.assertEqual(bot.step(), ["INFO stopped by operator"])
                self.assertEqual(launch.call_count,3)

    @unittest.skipUnless(sys.platform == "linux", "Requires GNU mv")
    def test_operator_settings_and_no_overwrite(self):
        install = """
            MT_WORK=$PWD/tmp
            DEFAULT_USER=$(id -un)
            DEFAULT_USER_DIRECTORY=$PWD
            runuser(){ shift 3; "$@"; }
            chown(){ return 0; }
            MT_MODE=duo
            G_SERVER_NAME=test
            mkdir -p tmp/new
            install_mt
        """
        self.shell(install)
        settings = self.root/"MTGuardian/MTGuardian.settings"
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
        self.assertIn("MT_ROLE=duo",settings.read_text())
        self.assertTrue(os.access(self.root/"moontrader/start_mt.sh",os.X_OK))
        self.shell(install.replace("MT_MODE=duo","MT_MODE=core"),ok=False)
        self.assertIn("MT_ROLE=duo",settings.read_text())

    def test_legacy_update_cannot_overwrite_controller(self):
        # The dedicated maintenance command owns live updates and rollback.
        script = """
            MT_WORK=$PWD/tmp MT_LIB=$PWD/lib MT_ETC=$PWD/etc MT_SYSTEMD=$PWD/units
            MT_COMMAND=$PWD/launcher
            systemctl(){ echo "$*" >> calls; }
            mkdir lib
            echo old >lib/guardian.py
            main --update-guardian
        """
        self.shell(script, ok=False)
        self.assertEqual((self.root/"lib/guardian.py").read_text().strip(), "old")
        self.assertFalse((self.root/"calls").exists())

    def test_auto_and_manual_flags(self):
        settings = self.root/"settings"
        with patch.object(g,"SETTINGS",settings), patch.object(g,"processes",return_value=[]), \
             patch.object(g,"pane",return_value=""), patch.object(g,"server_pid",return_value="1"), \
             patch.object(g,"tmux",side_effect=RuntimeError("captured")) as tm:
            for role, cmd in [("core","./MTCore --no-update"),
                              ("monitor","./BotClient"),
                              ("watchdog","./MTCore --watchdog-mode --no-update")]:
                settings.write_text(self.shell("DEFAULT_USER_DIRECTORY=$PWD MT_MODE="+role+"; write_settings"))
                obj=g.Guardian(role)
                obj.exe.parent.mkdir(exist_ok=True,parents=True)
                obj.exe.touch(mode=0o700)
                if role=="core":
                    with self.assertRaisesRegex(RuntimeError,"Missing default profile"):
                        obj.start({},auto=True)
                    prof=Path(obj.settings["MT_DEFAULT_PROFILE_CONFIG"])
                    prof.parent.mkdir(parents=True)
                    prof.touch()
                for auto in [True,False]:
                    with self.assertRaisesRegex(RuntimeError,"captured"):
                        obj.start({},auto=auto)
                    expected="./MTCore" if role=="core" and not auto else cmd
                    self.assertEqual(tm.call_args.args[-1],"exec "+expected)
                if role=="core":
                    prof.unlink()



if __name__ == "__main__":
    unittest.main()
