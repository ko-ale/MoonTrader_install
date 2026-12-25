#!/usr/bin/env python3
"""Read-only MTCore observer. Only events from the selected PID, starting at EOF."""

import argparse
import dataclasses
import datetime
import os
import pwd
import re
import stat
import sys
import time
from pathlib import Path

PROC = Path("/proc")
BUDGET = 2 * 1024 * 1024
MAX_LINE = 128 * 1024
VERSION_ERROR = b"Unhandled WatchdogFromClientMessageProcessor message ALGORITHM_VERSION_REQUEST"
HEART = re.compile(rb"^CorePerformanceMonitor\(\d+\)\.MonitorLoop$")


def identity(pid):
    fields = (PROC / str(pid) / "stat").read_bytes().rsplit(b") ", 1)[1].split()
    return int(fields[19]), fields[0].decode("ascii")


def choose_pid():
    pids = []
    for path in PROC.glob("[0-9]*/comm"):
        try:
            if path.read_bytes().strip() == b"MTCore":
                pids.append(int(path.parent.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    if len(pids) != 1:
        raise ValueError("Specify --pid for exactly one MTCore")
    return pids[0]


def context(pid):
    proc = PROC / str(pid)
    if (proc / "comm").read_bytes().strip() != b"MTCore":
        raise ValueError("Expected MTCore")
    args = (proc / "cmdline").read_bytes().split(b"\0")
    role = "watchdog" if b"--watchdog-mode" in args else "core"
    home = Path(pwd.getpwuid(proc.stat().st_uid).pw_dir)
    return role, home / ".config/moontrader-data/logs" / role


@dataclasses.dataclass
class Offset:
    pos: int
    partial: bytes = b""
    discard: bool = False


class Tails:
    """Follow regular logs only. Skip existing content at startup and handle rotation."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.files = {}
        self.initial = True
        self.fault = False
        self.gap = False

    def poll(self):
        new = {}
        self.fault = False
        self.gap = False
        try:
            paths = [p for p in self.directory.iterdir() if p.name.endswith(".log")]
        except OSError:
            self.fault = True
            return
        for path in paths:
            try:
                if not stat.S_ISREG(path.lstat().st_mode):
                    continue
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as f:
                    s = os.fstat(fd)
                    key = (s.st_dev, s.st_ino)
                    if key in new or not stat.S_ISREG(s.st_mode):
                        continue
                    rec = self.files.get(key)
                    if rec is None:
                        rec = Offset(s.st_size if self.initial else 0)
                    if s.st_size < rec.pos:
                        rec = Offset(0)
                    if s.st_size - rec.pos > BUDGET:
                        rec = Offset(s.st_size - BUDGET, discard=True)
                        self.gap = True
                    new[key] = rec
                    if s.st_size == rec.pos:
                        continue
                    f.seek(rec.pos)
                    raw = f.read(s.st_size - rec.pos)
                    rec.pos += len(raw)
                    parts = (rec.partial + raw).split(b"\n")
                    rec.partial = parts.pop()
                    for line in parts:
                        if not rec.discard and len(line) <= MAX_LINE:
                            yield line
                        rec.discard = False
                    if len(rec.partial) > MAX_LINE:
                        rec.partial = b""
                        rec.discard = True
                        self.gap = True
            except FileNotFoundError:
                continue
            except OSError:
                self.fault = True
        self.files = new
        self.initial = False
        if not new:
            self.fault = True


class Health:
    def __init__(self, pid, start, grace=120, stale=95):
        self.pid = str(pid).encode()
        self.start, self.grace, self.stale = start, grace, stale
        self.last = None
        self.stamp = None
        self.last162 = None
        self.prev = {}
        self.count162 = 0

    def sample(self, now, state, tails):
        for line in tails.poll():
            fields = line.split(b"|", 7)
            if len(fields) < 7 or fields[3] != self.pid:
                continue
            method, message = fields[5:7]
            if (
                HEART.fullmatch(method)
                and fields[1].isdigit()
                and len(fields[1]) <= 20
                and (self.stamp is None or int(fields[1]) > self.stamp)
            ):
                self.stamp = int(fields[1])
                self.last = now
            if (
                method.startswith(b"BaseMessageProcessor(")
                and VERSION_ERROR in message
                and b"(162)" in message
            ):
                self.last162 = now
                self.count162 += 1
        flags = {
            "PROCESS_STOPPED": state in ("T", "t"),
            "LOG_UNAVAILABLE": tails.fault,
            "LOG_GAP": tails.gap,
            "NO_HEARTBEAT_OBSERVED": self.last is None and now - self.start >= self.grace,
            "HEARTBEAT_STALE": self.last is not None and now - self.last >= self.stale,
            "UNHANDLED_162": self.last162 is not None and now - self.last162 < 300,
        }
        events = []
        for name, active in flags.items():
            if active != self.prev.get(name, False):
                if active:
                    events.append("WARN " + name)
                elif name != "UNHANDLED_162":
                    events.append("CLEAR " + name)
        if self.last is not None and not self.prev.get("seen", False):
            events.append("INFO FIRST_HEARTBEAT")
        flags["seen"] = self.last is not None
        self.prev = flags
        return events


def report(pid, event):
    utc = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    print(f"{utc} pid={pid} {event}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--log-dir", type=Path)
    parser.add_argument("--seconds", type=int, default=180, help="0 = watch until process exits")
    parser.add_argument("--expected-start", type=int, help="Linux start time in ticks")
    parser.add_argument("--parent", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error("seconds must be nonnegative")
    pid = args.pid if args.pid is not None else choose_pid()
    start, state = identity(pid)
    if args.expected_start is not None and args.expected_start != start:
        raise ValueError("PID changed")
    role, default = context(pid)
    reader = Tails(args.log_dir or default)
    t0 = time.monotonic()
    tracker = Health(pid, t0)
    report(pid, "INFO OBSERVING " + role)
    while True:
        if args.parent and os.getppid() != args.parent:
            return 0
        try:
            token, state = identity(pid)
        except (ProcessLookupError, FileNotFoundError):
            token = None
        if start != token or state in ("X", "Z"):
            report(pid, "INFO PROCESS_ENDED")
            return 3
        now = time.monotonic()
        for event in tracker.sample(now, state, reader):
            report(pid, event)
        if args.seconds and now - t0 >= args.seconds:
            age = "unknown" if tracker.last is None else str(int(now - tracker.last)) + "s"
            report(pid, f"INFO END heartbeat_age={age} unhandled_162={tracker.count162}")
            return 0
        time.sleep(2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, ValueError, KeyError) as err:
        print(
            "ERROR observer cannot bind to the selected MTCore or logs:",
            type(err).__name__,
            file=sys.stderr,
        )
        sys.exit(2)
