"""Fresh setup fixtures. Run python3 -IB tests/check_setup.py. No root, services, network or package operations."""
from pathlib import Path
import ast
import hashlib
import re
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "install.sh"
SCRIPT = SOURCE.read_text()
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
DRIVER = ["/bin/bash", "--noprofile", "--norc"]
WATCHDOG_INPUT = "/usr/bin/python3 -IB ./firstboot.py --watchdog-input"


def run(cmd, stdin="", cwd=None):
    return subprocess.run(DRIVER + ["-c", cmd], input=stdin, text=True, capture_output=True,
                          env=ENV, timeout=15, cwd=cwd)


def definitions(names):
    return "\n".join(re.search("^" + name + r"\(\) \{.*?^\}", SCRIPT, re.M | re.S)[0]
                     for name in names.split())


def shell_ok(cmd, stdin=""):
    result = run(cmd, stdin)
    if result.returncode:
        raise AssertionError((result.returncode, result.stdout, result.stderr))
    return result.stdout


class Setup(unittest.TestCase):
    def test_syntax_and_modes(self):
        subprocess.run(DRIVER + ["-n", str(SOURCE)], check=True)
        for args in ([], ["--repair-fail2ban"], ["--update-guardian"], ["--core-setup", "--duo-setup"]):
            result = subprocess.run(DRIVER + [str(SOURCE), *args], input="", text=True,
                                    capture_output=True, env=ENV, timeout=10)
            self.assertEqual(result.returncode, 2)
        result = subprocess.run(DRIVER + [str(SOURCE), "--help"], input="", text=True,
                                capture_output=True, env=ENV, check=True, timeout=10)
        self.assertIn("Ubuntu 24.04", result.stdout)

    def test_manifest_and_staging(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            names = ["install.sh", "firstboot.py", "guardian.py", "mt_health.py", "policy.py"]
            for name in names:
                (base / name).write_text(SCRIPT if name == "install.sh" else "# " + name)
            manifest = base / "SHA256SUMS"
            lines = [hashlib.sha256((base / name).read_bytes()).hexdigest() + "  " + name + "\n"
                     for name in names]
            manifest.write_text("".join(lines))
            code = "source ./install.sh\n"
            if sys.platform == "darwin":
                # BSD sha256sum has no --strict or --quiet.
                code += 'sha256sum() { command shasum -a 256 -c "$4"; }\n'
            code += "verify_bundle"
            result = run(code + " && MT_WORK=$(mktemp -d ./test.XXXXXXXX) && stage_controller", cwd=base)
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest.write_text("".join(lines[:-1]))
            self.assertNotEqual(run(code, cwd=base).returncode, 0)
            manifest.write_text("".join(lines))
            (base / "guardian.py").write_text("# changed")
            self.assertNotEqual(run(code, cwd=base).returncode, 0)
            (base / "guardian.py").unlink()
            (base / "guardian.py").symlink_to(base / "mt_health.py")
            self.assertNotEqual(run(code, cwd=base).returncode, 0)

    def test_roles(self):
        prefix = definitions("setup_automatic guardian_options clean_guardian_name write_settings")
        prefix += r"""
log(){ :; }
hostname(){ echo my-hostname; }
DEFAULT_USER_DIRECTORY=/root
setup_automatic
"""
        data = "invalid\n123456:" + "a" * 24 + "\nnot-chat\n-1 2\n"
        for mode, name, wanted, args in (
            ("core", "localhost\n-abc\ntwo names\n" + "z" * 64 + "\n \u200bHost–05 ", "host-05", "--no-update"),
            ("duo", "", "my-hostname", "--watchdog-mode --no-update"),
            ("duo", "Alpha_1", "Alpha_1", "--watchdog-mode --no-update"),
        ):
            shell = prefix + f"\nMT_MODE={mode}\nMT_AUTO_CORE={int(mode=='core')}\nguardian_options && write_settings"
            out = shell_ok(shell, name + "\n" + data)
            self.assertIn(f"MT_ROLE={mode}\n", out)
            self.assertIn(f"MT_CORE_SERVER_NAME='{wanted}'", out)
            self.assertIn(f"MT_CORE_ARGS='{args} '", out)
            self.assertIn("BOT_CLIENT_ARGS=''", out)
            self.assertIn("TG_CHAT_ID='-1 2'", out)

    def test_units(self):
        defs = definitions("session_unit guardian_unit firstboot_unit") + r"""
DEFAULT_USER=root
DEFAULT_USER_DIRECTORY=/root
MT_LIB=/usr/local/lib/moontrader
"""
        for duo in [0, 1]:
            sessions = ["-watchdog", "-monitor"] if duo else [""]
            names = " ".join(f"moontrader-session{s}.service" for s in sessions)
            body = "\n".join(f"session_unit '{s}'" for s in sessions)
            units = shell_ok(defs + f"\nMT_AUTO_DUO={duo}\n" + body + f"\nguardian_unit {names}\nfirstboot_unit")
            self.assertEqual(units.count("UMask=0077"), len(sessions) + 2)
            self.assertEqual(units.count("User=root"), len(sessions) + 2)
            self.assertIn(f"After=network-online.target {names} mtguardian.service", units)
            self.assertIn("ExecStart=/usr/bin/python3 -I -u /usr/local/lib/moontrader/guardian.py --watch", units)
            self.assertIn("ExecStart=/usr/bin/python3 -I -B -u /usr/local/lib/moontrader/firstboot.py" +
                          (" --duo" if duo else "") + "\n", units)
            self.assertIn("TimeoutStartSec=" + ("360" if duo else "240"), units)
            for s in sessions:
                self.assertIn(f"ExecStart=/usr/bin/tmux -L moontrader{s} -f /dev/null", units)

    def test_hosts_file(self):
        source = SCRIPT.split("<<'MT_LOCAL_HOSTNAME'\n")[1].split("\nMT_LOCAL_HOSTNAME")[0]
        scope = {"__name__": "fixture"}
        exec(compile(ast.parse(source), "<hostname>", "exec"), scope)
        update = scope["hosts_update"]
        self.assertEqual(update(b"127.0.1.1 old old.test # old", "old", "new"), b"127.0.1.1 new old.test # old")
        with self.assertRaises(RuntimeError):
            update(b"192.0.2.1 new", "old", "new")

    def test_ssh_jail(self):
        shell_ok(definitions("ssh_port check_jail").replace("/usr/sbin/sshd -T", "false") + r"""
for p in 1 22 2222 65535; do [[ $(SSH_CONNECTION="a b c $p" ssh_port) == "$p" ]] || exit 1; done
for p in 0 65536 x 00022 '2 3'; do if SSH_CONNECTION="a b c $p" ssh_port >/dev/null; then exit 2; fi; done
systemctl(){ [[ $bad != "$1" && $2 == --quiet && $3 == fail2ban ]]; }
fail2ban-client(){
    [[ $bad != "$1" && $bad != "$3" ]] || return 1
    case "$1 $2 $3" in
      'status sshd ') return 0 ;;
      'get sshd maxretry') echo 3 ;;
      'get sshd findtime') echo 3600 ;;
      'get sshd bantime') echo 86400 ;;
      'get sshd actions') printf 'Header here\nmock\n' ;;
      'get sshd action') [[ $4 == mock && $5 == port ]] && echo 2222 ;;
      *) return 1 ;;
    esac
}
bad=none
check_jail 2222 || exit 3
if check_jail 22; then exit 4; fi
for bad in is-active is-enabled status maxretry findtime bantime actions action; do
    if check_jail 2222; then exit 5; fi
done
""")

    def test_watchdog_input(self):
        source = definitions("watchdog_input")
        self.assertEqual(source.count(WATCHDOG_INPUT), 1)
        body = source.replace(WATCHDOG_INPUT, "watchdog_mock") + r"""
watchdog_mock(){
    [[ -z ${MT_WATCHDOG_TOKEN+x} ]] || return 21
    printf '%s\n' "$answer"
    return "$status"
}
IFS= read -r status && IFS= read -r answer || exit 20
export MT_WATCHDOG_TOKEN=old
watchdog_input || { [[ -z ${MT_WATCHDOG_TOKEN+x} ]] && exit 17; exit 22; }
if env | grep -q '^MT_WATCHDOG_TOKEN='; then exit 18; fi
[[ $MT_WATCHDOG_TOKEN == "$answer" ]]
"""
        valid = "09aBcYzX" * 8
        for status, secret, expected in [(0, valid, 0), (0, "af09"*16, 0), (1, valid, 17), (130, "", 17)] + [
                (0, invalid, 17) for invalid in ("", "f"*63, "0"*65, " "*64, "f"*63+"ñ", valid+"\r",
                                                "f"*63+"!", "f"*63+"_", "f"*63+"-", "f"*63+" ")]:
            result = run(body, f"{status}\n{secret}\n")
            self.assertEqual(result.returncode, expected)
            self.assertEqual(result.stdout + result.stderr, "")

    def test_watchdog_stage(self):
        body = re.search(r'^        builtin printf [^\n]*"\$MT_WATCHDOG_TOKEN" [^\n]*\n'
                         r'        [^\n]*\n        [^\n]*\n            log error [^\n]*$',
                         SCRIPT, re.M)[0]
        self.assertIn(".watchdog-setup", body)
        body = r"""
set -o pipefail
DEFAULT_USER_DIRECTORY=$PWD
DEFAULT_USER=fixture
log(){ exit 19; }
runuser(){
    [[ $1 == -u && $2 == fixture && $3 == -- && $4 == /bin/bash && $5 == -c &&
       $8 == "$PWD/MTGuardian/.watchdog-setup" && "$*" != *"$MT_WATCHDOG_TOKEN"* ]] || return 23
    shift 3
    "$@"
}
IFS= read -r MT_WATCHDOG_TOKEN || exit 18
""" + body
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/"MTGuardian"/".watchdog-setup"
            path.parent.mkdir()
            sample = "Yz09" * 16 + "\n"
            result = run(body, sample, td)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(sample.strip(), result.stdout + result.stderr)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_bytes(), sample.encode())
            self.assertEqual(run(body, "B"*64+"\n", td).returncode, 19)
            self.assertEqual(path.read_bytes(), sample.encode())

    def test_install_order(self):
        body = definitions("setup_automatic clean_guardian_name guardian_options watchdog_input get_mt_link main")
        body = body.replace(WATCHDOG_INPUT, "watchdog_mock")
        body = body.replace("/usr/bin/python3 -IB ./policy.py", "updatepolicy")
        body = body.replace("/usr/bin/python3 -I -c", "versioncheck")
        body = body[:body.index("    exec 9>")] + body[body.index("    get_user ||"):]
        body = body.replace('rm -f "$MT_WORK/MoonTrader.tar.xz"', ":")
        body = body.replace("command -v wget", "false").replace("command -v xz", "false")
        for literal in ["exec 9>", "rm -", "/usr/bin/python3", "mktemp", "/usr/sbin/sshd", "| /bin/bash"]:
            self.assertNotIn(literal, body)
        body += r"""
log(){ if [[ "$1" == error ]]; then echo "ERR $2"; exit 91; fi; }
check_platform(){ CPU_ARCH=AMD64; }
verify_bundle(){ :; }
get_user(){ DEFAULT_USER=root; DEFAULT_USER_DIRECTORY=/root; }
hostname(){ echo foo; }
fresh_host(){ echo FRESH; }
ssh_port(){ echo 22; }
stage_controller(){ :; }
exec 3>&1
watchdog_mock(){
    echo WATCHDOG_INPUT >&3
    IFS= read -r secret || return 2
    printf '%s\n' "$secret"
    [[ $err != watchdog ]]
}
updatepolicy(){
    [[ $TELEGRAM_BOT_TOKEN && $TELEGRAM_CHAT_ID ]] || [[ $1 == verify ]] || exit 55
    [[ $MT_MODE == core || $MT_WATCHDOG_TOKEN && $MT_CONTROL_TOKEN && $MT_CONTROL_CHAT == 2001 || $1 == verify ]] || exit 56
    echo POLICY "$1"
    if [[ $1 == verify ]]; then ((v+=1)); fi
    [[ $err != "$1$v" ]]
}
install_package(){ echo PACKAGE "$1"; }
update_packages(){ echo UPDATE; }
fetch_archive(){ [[ $1 == https://cdn3.moontrader.com/* ]]; }
unpack_archive(){ :; }
configure_libtommath(){ :; }
versioncheck(){ :; }
enable_swap(){ :; }
systemctl(){ [[ $1 == is-active ]] || exit 5; return 1; }
setup_time(){ :; }
setup_jail(){ echo JAIL; }
set_core_hostname(){ echo HOST; }
install_mt(){ echo MT "$MT_MODE"; }
runuser(){
    IFS= read -r token || return 1
    case "$8" in
        */.watchdog-setup) [[ $token == "$MT_WATCHDOG_TOKEN" ]] && echo WATCHDOG ;;
        */.duo-setup) read -r chat && [[ $token == "$MT_CONTROL_TOKEN" && $chat == 2001 ]] && echo STAGE ;;
        *) return 1 ;;
    esac
}
install_controller(){ [[ -z "$MT_WATCHDOG_TOKEN" && -z "$MT_CONTROL_TOKEN" && -z "$TELEGRAM_BOT_TOKEN" ]] && echo CONTROLLER; }
prepare_firstboot(){ echo SETUP; }
reboot_after_install(){ echo REBOOT; }
v=0
"""
        for mode in ("core", "duo"):
            creds, control = "123456:" + "x" * 24, "654321:" + "y" * 24
            watchdog = "A09z" * 16
            inp = "test-server\n" + creds + "\n-2044\n"
            if mode == "duo":
                inp += watchdog + "\n" + control + "\n-2044\n2001\n"
            failures = ["prepare0", "verify1", "verify2", "none"]
            if mode == "duo":
                failures.append("watchdog")
            for failure in failures:
                result = run(body + "\nerr=" + failure + "\nmain --" + mode + "-setup", inp)
                self.assertEqual(result.returncode, 0 if failure == "none" else 91, result.stderr)
                for secret in (creds, control, watchdog):
                    self.assertNotIn(secret, result.stdout + result.stderr)
                trace = result.stdout.splitlines()
                self.assertEqual(trace.count("WATCHDOG_INPUT"), int(mode == "duo"))
                prefix = ["FRESH", "WATCHDOG_INPUT"] if mode == "duo" else ["FRESH"]
                if failure == "watchdog":
                    self.assertEqual(trace, prefix + ["ERR Watchdog setup cancelled."])
                    continue
                self.assertEqual(trace[:len(prefix)+1], prefix + ["POLICY prepare"])
                if failure != "none":
                    self.assertNotIn("REBOOT", trace)
                    if failure != "verify2":
                        self.assertNotIn("MT " + mode, trace)
                    if failure == "prepare0":
                        self.assertNotIn("UPDATE", trace)
                else:
                    self.assertEqual(trace[-4:], ["CONTROLLER", "SETUP", "POLICY verify", "REBOOT"])
                    self.assertEqual(trace.count("POLICY verify"), 2)
                    self.assertIn("PACKAGE needrestart", trace)
                    self.assertEqual("WATCHDOG" in trace, mode == "duo")
                    self.assertEqual("STAGE" in trace, mode == "duo")
                    self.assertEqual("HOST" in trace, mode == "core")


if __name__ == "__main__":
    unittest.main()
