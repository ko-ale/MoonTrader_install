#!/usr/bin/python3 -I
"""One MoonTrader role per machine. Runs as the installation owner."""

import argparse
import fcntl
import json
import os
import pwd
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mt_health as health

META = Path("/etc/moontrader/install.json")
HOME = Path.home()
DATA = HOME / "MTGuardian"
SETTINGS = DATA / "MTGuardian.settings"
STATE = DATA / ".guardian-state.json"
TMUX = ["/usr/bin/tmux", "-L", "moontrader", "-f", "/dev/null"]
ROLES = {"core": "MTCore", "watchdog": "Watchdog", "monitor": "Telegram Bot Monitor"}
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def ensure(ok, why):
    if not ok:
        raise RuntimeError(why)


def write_private(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(text.encode())
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def parse_settings(text):
    """Read literal assignments, never source, interpolate, or evaluate shell."""
    result = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.strip().partition("=")
        ensure(
            sep and re.fullmatch("[A-Z_][A-Z_0-9]*", key) and key not in result,
            f"Invalid or duplicate setting at line {n}",
        )
        parts = shlex.split(value, comments=True)
        ensure(len(parts) <= 1, f"Quote the value at line {n}")
        result[key] = parts[0] if parts else ""
    return result


def arguments(settings, role):
    if role == "monitor":
        return shlex.split(settings.get("BOT_CLIENT_ARGS", ""))
    args = shlex.split(settings.get("MT_CORE_ARGS", ""))
    ensure(("--watchdog-mode" in args) == (role == "watchdog"), "Role conflicts with MT_CORE_ARGS")
    return args


def binary(settings, role):
    root = Path(settings["MT_CORE_DIR"])
    ensure(root.is_absolute(), "MT_CORE_DIR must be absolute")
    return root / ("BotClient/BotClient" if role == "monitor" else "MTCore")


def lock():
    f = (DATA / ".guardian.lock").open("a")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def read_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save(state):
    write_private(STATE, json.dumps(state) + "\n")


def processes():
    result = []
    for p in Path("/proc").glob("[0-9]*/comm"):
        try:
            if p.read_bytes().strip() in (b"MTCore", b"BotClient"):
                pid = int(p.parent.name)
                if health.identity(pid)[1] not in ("X", "Z"):
                    result.append(pid)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return result


def tmux(*args, check=True):
    return subprocess.run(
        TMUX + list(args), capture_output=True, check=check, timeout=10, text=True
    )


def pane_info():
    result = tmux("list-panes", "-a", "-F", "#{session_name} #{pane_id} #{pane_pid}", check=False)
    rows = [row.split() for row in result.stdout.splitlines() if row.startswith("mt ")]
    if not rows:
        return "", ""
    if len(rows) != 1 or len(rows[0]) != 3:
        return "", "conflict"
    return rows[0][1], rows[0][2]


def pane():
    return pane_info()[1]


def marker(record):
    try:
        info = Path(f"/tmp/{record['pid']}.cscdat").lstat()
    except FileNotFoundError:
        return False
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and info.st_nlink == 1
        and info.st_mtime >= record["since"]
    )


def allowed(history, now):
    return [t for t in history if t > now - 600]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def notify(settings, event):
    print(event, flush=True)
    token = settings.get("TG_API_TOKEN")
    if not token or event.startswith("INFO "):
        return
    if not re.fullmatch(r"[0-9]+:[\w-]+", token):
        print("Invalid Guardian notification token", flush=True)
        return
    for chat in settings.get("TG_CHAT_ID", "").split():
        try:
            text = settings.get("MT_CORE_SERVER_NAME", "MoonTrader") + " " + event
            data = urllib.parse.urlencode(dict(chat_id=chat, text=text)).encode()
            url = "https://api.telegram.org/bot" + token + "/sendMessage"
            with urllib.request.build_opener(NoRedirect()).open(url, data, timeout=5) as r:
                ensure(json.load(r).get("ok"), "Telegram error")
        except Exception:
            # Even the exception text can contain the token.
            print("Telegram delivery failed", flush=True)


class Guardian:
    def __init__(self, role):
        self.role = role
        self.settings = parse_settings(SETTINGS.read_text())
        self.args = arguments(self.settings, role)
        self.exe = binary(self.settings, role)
        self.tracking = None
        self.conflict = False
        self.stopped = False

    def matches(self, rec):
        try:
            pid = rec["pid"]
            p = Path("/proc") / str(pid)
            return (
                rec["boot"] == BOOT
                and rec["role"] == self.role
                and p.stat().st_uid == os.getuid()
                and health.identity(pid)[0] == rec["start"]
                and (p / "exe").samefile(self.exe)
                and pane() == str(pid)
            )
        except (OSError, KeyError):
            return False

    def start(self, state, auto=False, no_update=False):
        ensure(not processes() and not pane(), "Existing process or occupied tmux session")
        ensure(
            tmux("has-session", "-t", "=base", check=False).returncode == 0,
            "Check moontrader-session.service",
        )
        ensure(
            self.exe.is_file() and os.access(self.exe, os.X_OK),
            "Missing executable for selected role",
        )
        if (
            auto
            and self.role == "core"
            and "--profile" not in self.args
            and not any(a.startswith("--profile=") for a in self.args)
        ):
            ensure(
                Path(self.settings["MT_DEFAULT_PROFILE_CONFIG"]).is_file(),
                "Missing default profile",
            )
        args = list(self.args)
        if no_update:
            ensure(self.role != "monitor", "--no-update is an MTCore option")
            if "--no-update" not in args:
                args.append("--no-update")
        since = time.time()
        command = "exec " + shlex.join(["./" + self.exe.name, *args])
        tmux(
            "new-session",
            "-d",
            "-s",
            "mt",
            "-n",
            self.exe.name,
            "-c",
            str(self.exe.parent),
            command,
        )
        for _ in range(60):
            pid = pane()
            if pid.isdigit():
                pid = int(pid)
                try:
                    record = dict(
                        pid=pid,
                        start=health.identity(pid)[0],
                        boot=BOOT,
                        role=self.role,
                        since=since,
                    )
                    if self.matches(record):
                        state["running"] = record
                        save(state)
                        return
                except (ProcessLookupError, FileNotFoundError):
                    pass
            time.sleep(0.1)
        raise RuntimeError("Launch not confirmed. Inspect MoonTrader --status before retrying.")

    def stop(self, state):
        rec = state.get("running")
        ensure(rec and self.matches(rec), "No owned process to stop")
        target, pid = pane_info()
        ensure(
            pid == str(rec["pid"]) and re.fullmatch(r"%[0-9]+", target) and self.matches(rec),
            "Process changed",
        )
        tmux("send-keys", "-t", target, "C-c")
        state.pop("running")
        save(state)

    def step(self):
        state = read_state()
        rec = state.get("running")
        if not rec:
            return []
        pids = processes()
        if pids:
            if pids != [rec["pid"]] or not self.matches(rec):
                if not self.conflict:
                    self.conflict = True
                    return ["WARN unmanaged or multiple processes. Automatic start blocked."]
                return []
            self.conflict = False
            if self.role == "monitor":
                stopped = health.identity(rec["pid"])[1] in ("T", "t")
                if self.stopped != stopped:
                    self.stopped = stopped
                    return [("WARN" if stopped else "CLEAR") + " PROCESS_STOPPED"]
                return []
            pid = rec["pid"]
            if self.tracking != rec:
                self.tracking = rec
                self.reader = health.Tails(health.context(pid)[1])
                self.health = health.Health(pid, time.monotonic())
            start, status = health.identity(pid)
            if start == rec["start"]:
                return self.health.sample(time.monotonic(), status, self.reader)
            return []
        if pane():
            return []
        state.pop("running")
        save(state)  # no repeated launch on ambiguous exit or failed start
        reboot = BOOT != rec["boot"]
        if not reboot and not marker(rec):
            return ["WARN process ended without crash marker. Manual start required."]
        history = allowed(state.get("restarts", []), time.time())
        if len(history) >= 3:
            return ["WARN restart limit reached (3/600s)"]
        state["restarts"] = history + [time.time()]
        save(state)
        try:
            self.start(state, auto=True)
        except (RuntimeError, subprocess.SubprocessError, OSError, KeyError):
            return ["WARN automatic start failed. Check settings, binary and profile."]
        return ["START after reboot" if reboot else "RESTART after crash marker"]

    def watch(self):
        notify(self.settings, "INFO Guardian active / " + ROLES[self.role])
        while True:
            try:
                with lock():
                    events = self.step()
            except (FileNotFoundError, ProcessLookupError):
                events = []
            for event in events:
                notify(self.settings, event)
            time.sleep(3)


def main():
    parser = argparse.ArgumentParser(description="MoonTrader controller")
    g = parser.add_mutually_exclusive_group()
    for opt in ("status", "stop", "attach", "no-update", "watch"):
        g.add_argument("--" + opt, action="store_true")
    a = parser.parse_args()
    meta = json.loads(META.read_text())
    user = meta["user"]
    if os.getuid() == 0 and user != "root":
        os.execv(
            "/usr/sbin/runuser",
            ["runuser", "-u", user, "--", "/usr/bin/python3", "-I", __file__, *sys.argv[1:]],
        )
    ensure(pwd.getpwuid(os.getuid()).pw_name == user, "Use the installation owner")
    os.umask(0o077)
    guard = Guardian(meta["role"])
    if a.watch:
        guard.watch()
        return
    with lock():
        state = read_state()
        if a.status:
            print(
                ROLES[guard.role],
                "managed" if guard.matches(state.get("running", {})) else "unmanaged or stopped",
                "PIDs",
                processes(),
            )
            return
        if a.stop:
            guard.stop(state)
            return
        if not a.attach:
            guard.start(state, no_update=a.no_update)
        ensure(pane(), "No MoonTrader session")
    if sys.stdin.isatty():
        os.execv(TMUX[0], TMUX + ["attach-session", "-t", "=mt"])


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as e:
        sys.exit(str(e) if isinstance(e, RuntimeError) else "Guardian error: " + type(e).__name__)
