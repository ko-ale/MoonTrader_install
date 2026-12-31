"""Exercise the real input dialog in an isolated PTY. Never print captured data."""
import errno
import hashlib
import os
from pathlib import Path
import pty
import re
import select
import shlex
import signal
import sys
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]


class Terminal(unittest.TestCase):
    def exercise(self, existing=False, key=b"x"):
        source = (ROOT / "install.sh").read_text()
        fn = re.search(r"^watchdog_input\(\) \{.*?^\}", source, re.M | re.S)[0]
        # Provide a stand-in boot ID off Linux. Only run the dedicated input entry point.
        runner = ("import runpy,sys; from pathlib import Path; from unittest.mock import patch\n"
                  "sys.argv=sys.argv[1:]\n"
                  "with patch.object(Path,'read_text',return_value='boot'):\n"
                  " runpy.run_path('./firstboot.py',run_name='__main__')")
        py = shlex.quote(sys.executable)
        fn = fn.replace("/usr/bin/python3 -IB", py + " -IB -c " + shlex.quote(runner))
        digest = "import hashlib,sys; print('RESULT '+hashlib.sha256(sys.stdin.buffer.read()).hexdigest())"
        script = fn + "\nwatchdog_input || exit 1\nbuiltin printf '%s' \"$MT_WATCHDOG_TOKEN\" | " + \
            py + " -IB -c " + shlex.quote(digest)
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(ROOT)
            os.execve("/bin/bash", ["bash", "--noprofile", "--norc", "-c", script],
                      {"PATH":"/usr/bin:/bin", "LC_ALL":"C"})
        data = bytearray()
        def wait_for(needle):
            limit = time.monotonic() + 8
            while needle not in data:
                timeout = limit - time.monotonic()
                if timeout <= 0 or not select.select([fd], [], [], timeout)[0]:
                    self.fail("Dialog timed out")
                try:
                    chunk = os.read(fd, 4096)
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
                    chunk = b""
                if not chunk:
                    self.fail("Input helper exited early")
                data.extend(chunk)
        try:
            wait_for(b"Select [G/e] > ")
            if existing:
                os.write(fd,b"e\n")
                wait_for(b"(hidden) > ")
                value = b"Gz09"*16
                os.write(fd, value + b"\n")
            else:
                os.write(fd,b"\n")
                wait_for(b"any key to continue.")
                match = re.findall(rb"(?m)^([a-f0-9]{64})\r?$",data)
                self.assertEqual(len(match),1)
                value = match[0]
                self.assertFalse(select.select([fd],[],[],0.1)[0])
                self.assertFalse(b"RESULT" in data)
                os.write(fd,key)
            expected = hashlib.sha256(value).hexdigest().encode()
            wait_for(b"RESULT " + expected)
            self.assertEqual(data.count(value), 0 if existing else 1)
            return expected
        finally:
            os.close(fd)
            if os.waitpid(pid,os.WNOHANG)[0] == 0:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                os.waitpid(pid,0)

    def test_existing_hidden_case_preserved(self):
        self.exercise(existing=True)

    def test_enter_issues_distinct_tokens_and_waits_for_one_key(self):
        self.assertNotEqual(self.exercise(), self.exercise(key=b"\r"))


if __name__ == "__main__":
    unittest.main()
