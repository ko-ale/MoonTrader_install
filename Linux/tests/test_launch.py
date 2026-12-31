"""Run without network, installed binaries, VPS or privileges."""
from pathlib import Path
import hashlib
import io
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import launch
import termius
import maintenance


class Entry(unittest.TestCase):
    def test_pins(self):
        for role in ("core", "duo"):
            script = termius.render("a"*40, role, ["test-vps"])
            subprocess.run(["/bin/bash", "-n"], input=script, text=True, check=True)
            args = shlex.split(script[1:-2])
            self.assertEqual(args[4:], ["a"*40, hashlib.sha256((ROOT/"launch.py").read_bytes()).hexdigest(),
                                        role, "test-vps"])
            # Execute only a corrupted download, which must exit before executing data.
            with patch.object(sys, "argv", ["-c", *args[4:]]), \
                 patch.object(launch.urllib.request, "urlopen", return_value=io.BytesIO(b"bad")), \
                 self.assertRaisesRegex(SystemExit, "checksum"):
                exec(args[3], {"__name__":"__main__"})
        for value in ("test-vps;echo", "vps\n", "h a", "$(uname)"):
            with self.assertRaises(ValueError):
                termius.render("a"*40, "core", [value])

    def test_download(self):
        def answer(url, timeout):
            p = ROOT / url.rsplit("/", 1)[1]
            response = io.BytesIO(p.read_bytes() + (b"tamper" if p.name == broken else b""))
            response.status = 200
            response.geturl = lambda: url
            return response
        for broken in (None, "SHA256SUMS", "guardian.py"):
            with tempfile.TemporaryDirectory() as work, patch.object(launch.urllib.request,"urlopen",answer):
                if broken:
                    with self.assertRaises(launch.Problem):
                        launch.download(Path(work), "b"*40)
                else:
                    launch.download(Path(work), "b"*40)
                    for key in launch.FILES:
                        self.assertEqual((Path(work)/key).read_bytes(), (ROOT/key).read_bytes())

    def test_existing_role_and_targets(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launch, "META", Path(tmp)/"meta"):
            self.assertIs(launch.existing("core", "demo", []), False)
            launch.META.write_text(json.dumps({"role":"duo"}))
            self.assertIsNone(launch.existing("core", "demo", ["other"]))
            st = Mock(st_uid=0,st_mode=0o100600,st_size=30)
            with patch.object(Path,"stat",return_value=st),patch.object(Path,"is_symlink",return_value=False), \
                 patch.object(Path,"is_file",return_value=True):
                self.assertIsNone(launch.existing("core","demo",["demo"]))
                self.assertIs(launch.existing("duo","demo",["demo"]), True)

    def test_menu(self):
        for role, installed, answer, fail, steps in [
            ("core",False,"",None,[]), ("duo",False,"U",None,[]),
            ("core",False,"INSTALL",None,["--core-setup"]),
            ("duo",False,"INSTALL",None,["--duo-setup"]),
            ("core",True,"",None,["check"]), ("core",True,"U",None,["check","upgrade"]),
            ("core",True,"u",None,["check","upgrade"]),
            ("duo",True,"U",None,["check","prepare","upgrade","finish"]),
            ("duo",True," u ",None,["check","prepare","upgrade","finish"]),
            ("duo",True,"U","upgrade",["check","prepare","upgrade"]),
            ("duo",True,"u","prepare",["check","prepare"]),
            ("duo",True,"P","prepare",["check","prepare"]),
            ("duo",True,"p","finish",["check","prepare","finish"]),
            ("duo",True,"P",None,["check","prepare","finish"]),
            ("duo",True,"q",None,["check"]), ("duo",True,"",None,["check"]),
            ("core",True,"U","check",["check"])
        ]:
            actions=[]
            def run(*cmd):
                actions.append(cmd[-1])
                return int(cmd[-1] == fail)
            with patch("builtins.input",return_value=answer),patch.object(launch.os.path,"lexists",return_value=False), \
                 patch.object(sys,"stdout",io.StringIO()):
                result=launch.operate(role,"lab",installed,run)
            self.assertEqual(result,int(bool(fail)))
            self.assertEqual(actions,steps)

    def test_menu_choices_and_labels(self):
        for mode, answer in [("core", "p"), ("duo", "A"), ("duo", "a")]:
            invoke = Mock(return_value=0)
            with patch("builtins.input", return_value=answer), patch.object(sys, "stdout", io.StringIO()) as out, self.assertRaises(launch.Problem):
                launch.operate(mode, "lab", True, invoke)
            self.assertIn("Update existing installation [U]", out.getvalue())
            self.assertEqual("Configure Profiles [P]" in out.getvalue(), mode == "duo")
            self.assertIn("Exit [Q]", out.getvalue())
            self.assertNotIn("[A]", out.getvalue())
            invoke.assert_called_once()
            self.assertEqual(invoke.call_args.args[-1], "check")

    def test_no_upgrade_after_blocked_check(self):
        invoke = Mock(return_value=1)
        with patch("builtins.input", return_value="u"), patch.object(sys, "stdout", io.StringIO()) as out, self.assertRaises(launch.Problem):
            launch.operate("duo", "lab", True, invoke)
        self.assertNotIn("[U]", out.getvalue())
        invoke.assert_called_once()

    def test_finish_resolves_pinned_wizard(self):
        owner = Mock(pw_uid=0,pw_name="root",pw_dir="/root")
        with patch.object(maintenance.sys.stdin,"isatty",return_value=True), \
             patch.object(maintenance.sys.stdout,"isatty",return_value=True), \
             patch.object(maintenance,"installed",return_value=b"identical"), \
             patch.object(maintenance.subprocess,"run",return_value=Mock(returncode=0)) as run:
            self.assertEqual(maintenance.finish(owner,{"firstboot.py":b"identical"}),0)
            self.assertEqual(run.call_args.args[0],["/usr/bin/python3","-IB","-u",
                             str(maintenance.LIB/"firstboot.py"),"--finish"])

            self.assertEqual(maintenance.finish(owner,{"firstboot.py":b"identical"},"prepare"),0)
            self.assertEqual(run.call_args.args[0],["/usr/bin/python3","-IB","-u",
                             str(maintenance.LIB/"firstboot.py"),"--prepare"])

    def test_observer_uses_current_boot_and_pid_only(self):
        state = dict(version=1,boot="example",roles={"core":dict(identity=["example",101,202],
                     count=3,last=75,open={})},boxes={"redacted":{}},wait={})
        owner = Mock(pw_uid=0)
        pid = (101,202)
        for label in ("ok","old","wrong","queue"):
            state["roles"]["core"]["last"] = 0 if label=="old" else 75
            state["boxes"]["redacted"] = {"x":1} if label=="queue" else {}
            with patch.object(Path,"read_text",return_value="example"), \
                 patch.object(maintenance,"read",return_value=json.dumps(state)), \
                 patch.object(maintenance.time,"monotonic",return_value=120), \
                 patch.object(sys,"stdout",io.StringIO()) as out:
                maintenance.observer(Path("data"),owner,"core",({},{"core": (301,202) if label=="wrong" else pid}))
            self.assertIn("[OK]" if label=="ok" else "[SEND]",out.getvalue())
            self.assertNotIn("redacted",out.getvalue())

    def test_installed_templates_can_be_checked_again(self):
        for role, cmd in [
            ("core","session_unit ''"), ("monitor","session_unit -monitor"),
            ("watchdog","session_unit -watchdog"), ("guard-core","guardian_unit moontrader-session.service"),
            ("guard-duo","guardian_unit moontrader-session-watchdog.service moontrader-session-monitor.service")]:
            script='source ./install.sh\nDEFAULT_USER=@OWNER@\n'+cmd
            data=subprocess.check_output(["/bin/bash","-c",script],cwd=ROOT)
            self.assertEqual(hashlib.sha256(data).hexdigest(),maintenance.TEMPLATE[role],role)


if __name__ == "__main__":
    unittest.main()
