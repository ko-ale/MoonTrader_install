#!/usr/bin/env python3
"""Offline tests. Use only a temporary log directory and one disposable sleep process."""

import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from mt_health import Health, Tails, context, identity


def hb(n, pid=123):
    return f"2026-12-24 16:57:11.084|{n}|INFO|{pid}|7|CorePerformanceMonitor(777).MonitorLoop|Core version: [0.7.26951]|\n".encode()


def msg(pid=123):
    return f"2026-12-24 17:10:09.465|1798132209465|ERROR|{pid}|478|BaseMessageProcessor(64).ProcessData|Unhandled WatchdogFromClientMessageProcessor message ALGORITHM_VERSION_REQUEST // msgType: ALGORITHM_VERSION_REQUEST (162)|\n".encode()


class Logs(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.p = self.d / "test.log"
        self.p.write_bytes(hb(1) + msg())
        self.h = Health(123, 0)
        self.t = Tails(self.d)
        self.assertEqual(self.events(0), [])

    def events(self, now, data=b"", state="S"):
        if data:
            with self.p.open("ab") as f:
                f.write(data)
        return self.h.sample(now, state, self.t)

    def test_existing_content_and_foreign_pid(self):
        self.assertEqual(self.events(119, hb(2, 124) + msg(124)), [])
        self.assertEqual(self.events(120), ["WARN NO_HEARTBEAT_OBSERVED"])
        self.assertEqual(self.events(124), [])
        self.assertIn("CLEAR NO_HEARTBEAT_OBSERVED", self.events(125, hb(3)))

    def test_old_heartbeat_after_rotation(self):
        self.events(1, hb(10))
        self.p.rename(self.d / "previous")
        self.p.write_bytes(hb(9))
        self.assertIn("WARN HEARTBEAT_STALE", self.events(96))

    def test_stale_despite_log_growth(self):
        self.assertEqual(self.events(1, hb(2)), ["INFO FIRST_HEARTBEAT"])
        self.assertEqual(self.events(95, hb(2)), [])
        self.assertEqual(self.events(96, b"other activity\n"), ["WARN HEARTBEAT_STALE"])
        self.assertEqual(self.events(100), [])
        self.assertEqual(self.events(101, hb(3)), ["CLEAR HEARTBEAT_STALE"])

    def test_version_error_is_distinct(self):
        self.assertEqual(self.events(2, msg()), ["WARN UNHANDLED_162"])
        self.assertEqual(self.events(4, msg()), [])
        self.assertEqual(self.events(100, hb(2)), ["INFO FIRST_HEARTBEAT"])
        self.assertEqual(self.h.count162, 2)
        self.assertEqual(self.events(305, hb(3)), [])
        self.assertEqual(self.events(306, msg()), ["WARN UNHANDLED_162"])

    def test_partial(self):
        self.assertEqual(self.events(1, hb(2)[:70]), [])
        self.assertEqual(self.events(2, hb(2)[70:]), ["INFO FIRST_HEARTBEAT"])

    def test_rotate(self):
        self.p.rename(self.d / "old.log.gz")
        self.p.write_bytes(hb(3))
        self.assertEqual(self.events(3), ["INFO FIRST_HEARTBEAT"])

    def test_truncate_and_resume(self):
        self.p.write_bytes(hb(3))
        self.assertEqual(self.events(3), ["INFO FIRST_HEARTBEAT"])

    def test_missing_and_symlink(self):
        self.p.rename(self.d / "old")
        self.p.symlink_to(self.d / "old")
        self.assertEqual(self.events(2), ["WARN LOG_UNAVAILABLE"])
        self.p.unlink()
        self.p.write_bytes(hb(4))
        self.assertIn("CLEAR LOG_UNAVAILABLE", self.events(4))

    def test_backlog(self):
        self.assertEqual(
            self.events(1, b"x" * 2200000 + b"\n" + hb(2)), ["WARN LOG_GAP", "INFO FIRST_HEARTBEAT"]
        )

    @unittest.skipUnless(Path("/proc/self/stat").is_file() and os.getenv("MT_ISOLATED_LINUX_TESTS")=="1",
                         "requires isolated Linux process tests")
    def test_stopped_process(self):
        child = self.d / "MTCore"
        shutil.copy(shutil.which("sleep"), child)
        with subprocess.Popen([str(child), "15"]) as proc:
            try:
                self.assertEqual(context(proc.pid)[0], "core")
                proc.send_signal(signal.SIGSTOP)
                for _ in range(50):
                    if identity(proc.pid)[1] == "T":
                        break
                    time.sleep(0.02)
                self.assertEqual(
                    self.events(1, state=identity(proc.pid)[1]), ["WARN PROCESS_STOPPED"]
                )
                proc.send_signal(signal.SIGCONT)
                for _ in range(50):
                    if identity(proc.pid)[1] != "T":
                        break
                    time.sleep(0.02)
                self.assertEqual(
                    self.events(2, state=identity(proc.pid)[1]), ["CLEAR PROCESS_STOPPED"]
                )
            finally:
                proc.kill()


if __name__ == "__main__":
    unittest.main(verbosity=2)
