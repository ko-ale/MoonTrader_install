"""Offline maintenance checks. No systemctl, application, package, tmux or network calls."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import maintenance as m


class Migration(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        old_umask = os.umask(0o077)
        self.addCleanup(os.umask, old_umask)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.code, self.release = root / "installed", root / "new"
        self.data = root / "MTGuardian"
        for path in (self.code, self.release, self.data):
            path.mkdir()
        (self.data / ".guardian.lock").touch()
        self.owner = SimpleNamespace(pw_dir=str(root), pw_uid=os.getuid())
        self.called = []
        self.identity = ({"core": (20, "sess")}, {"core": (100, 500)})
        self.previous = (33, "old")
        self.before = b"# installed guardian"
        self.after = b"# new guardian"
        self.name = self.code / "guardian.py"
        self.name.write_bytes(self.before)
        (self.release / "guardian.py").write_bytes(self.after)
        (self.release / "firstboot.py").write_bytes(b"# new helper")
        known = {(m.digest(self.before), None), (m.digest(self.before), m.digest(b"# old helper"))}
        lock = m.locked
        self.known = m.KNOWN
        for key, value in dict(locked=lambda path, uid, **kw: lock(path, os.getuid(), **kw),
                               BASE=self.release, LIB=self.code,
                               INSTALL_LOCK=root / "install.lock",
                               KNOWN={"core": known, "duo": known},
                               read=lambda path, uid=0: path.read_bytes(),
                               layout=lambda mode: self.owner,
                               service=lambda unit, owner: self.previous,
                               pinned=lambda pid: True,
                               control=self.control, snapshot=self.snapshot).items():
            stack.enter_context(patch.object(m, key, value))
        self.log = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(patch.object(os, "geteuid", return_value=0))
        stack.enter_context(patch.object(m.signal, "signal"))
        stack.enter_context(patch.object(m.time, "sleep"))
        stack.enter_context(patch.object(m.subprocess, "run", side_effect=AssertionError))
        self.fail = False

    def snapshot(self, mode, owner):
        return self.identity, " HB=1s"

    def control(self, *args):
        self.assertEqual(args, ("restart", m.GUARD))
        self.called.append(args)
        if self.fail:
            self.fail = False
            raise m.Blocked("test restart failure")
        self.previous = (1000 + len(self.called), "new")

    def test_check_does_not_create_files(self):
        self.assertEqual(m.main("core", "check"), 0)
        self.assertIn("[READY]", self.log.getvalue())
        self.assertFalse(m.INSTALL_LOCK.exists())
        self.assertEqual(list(self.code.iterdir()), [self.name])
        self.assertEqual(self.called, [])

    def test_new_and_repeat(self):
        self.assertEqual(m.main("core", "upgrade"), 0)
        self.assertEqual(self.name.read_bytes(), self.after)
        self.assertEqual((self.code / "firstboot.py").read_bytes(), b"# new helper")
        self.assertEqual(m.main("core", "upgrade"), 0)
        self.assertEqual(m.main("core", "check"), 0)
        self.assertEqual(len(self.called), 1)
        self.assertEqual(self.log.getvalue().count("[PRESENT]"), 2)

    def test_missing_helper_restored_to_absence(self):
        self.rollback("core", False)

    def test_existing_helper_restored(self):
        self.rollback("duo", True)

    def rollback(self, mode, existing):
        helper = self.code / "firstboot.py"
        if existing:
            helper.write_bytes(b"# old helper")
        self.fail = True
        old_ino = self.name.stat().st_ino
        with self.assertRaisesRegex(m.Blocked, "test restart failure"):
            m.main(mode, "upgrade")
        self.assertIn("[ROLLBACK]", self.log.getvalue())
        self.assertEqual(len(self.called), 2)
        self.assertEqual(self.name.read_bytes(), self.before)
        self.assertEqual(old_ino, self.name.stat().st_ino)
        self.assertEqual(helper.exists(), existing)
        if existing:
            self.assertEqual(helper.read_bytes(), b"# old helper")

    def test_process_change_before_restart(self):
        snapshots = [(self.identity, ""), (self.identity, ""), (None, ""), (self.identity, "")]
        with patch.object(m, "snapshot", side_effect=snapshots), self.assertRaisesRegex(m.Blocked, "before restart"):
            m.main("core", "upgrade")
        self.assertEqual(self.name.read_bytes(), self.before)
        self.assertEqual(self.called, [])

    def test_refuse_local_edits(self):
        (self.code / "firstboot.py").write_bytes(b"# custom")
        with self.assertRaisesRegex(m.Blocked, "Unknown"):
            m.main("core", "upgrade")
        self.assertEqual(self.called, [])

    def test_finish_is_separate(self):
        with patch.object(m, "finish", return_value=0) as helper:
            self.assertEqual(m.main("duo", "finish"), 0)
            helper.assert_called_once()
            with self.assertRaises(m.Blocked):
                m.main("core", "finish")
        self.assertEqual(self.called, [])
        self.assertEqual(self.name.read_bytes(), self.before)

    def test_prepare_is_duo_only_and_propagates_error(self):
        with patch.object(m, "finish", return_value=2) as helper:
            self.assertEqual(m.main("duo", "prepare"), 2)
            with self.assertRaises(m.Blocked):
                m.main("core", "prepare")
            helper.assert_called_once()
            self.assertEqual(helper.call_args.args[-1], "prepare")
        self.assertEqual(self.called, [])
        self.assertEqual(self.name.read_bytes(), self.before)

    def test_pilot_shared_pair(self):
        self.assertEqual(self.known["core"] & self.known["duo"], {m.PILOT_05})
        with patch.object(m, "KNOWN", self.known), patch.object(m, "digest", side_effect=lambda d: d):
            for mode in ("core", "duo"):
                for guard, helper in self.known[mode]:
                    m.compatible(mode, {"guardian.py":guard, "firstboot.py":helper}, {})
                for helper in (None, m.CORE_BOOT, "custom"):
                    with self.assertRaises(m.Blocked):
                        m.compatible(mode, {"guardian.py":m.PILOT_05[0], "firstboot.py":helper}, {})

    def test_untrusted_version_pair(self):
        for mode, other in [("core", "duo"), ("duo", "core")]:
            for guard, helper in self.known[mode] - {m.PILOT_05}:
                pair = {"guardian.py": guard, "firstboot.py": helper}
                with patch.object(m, "KNOWN", self.known), patch.object(m, "digest", side_effect=lambda d: d), self.assertRaises(m.Blocked):
                    m.compatible(other, pair, {})


if __name__ == "__main__":
    unittest.main()
