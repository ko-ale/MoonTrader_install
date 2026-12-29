#!/usr/bin/python3 -I
"""Run a single MoonTrader role or the Watchdog and BotClient pair. Runs as the installation owner."""

import argparse
import fcntl
import json
import os
import pwd
import re
import shlex
import signal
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
PAIR = ("watchdog", "monitor")
FLAGS = ("--no-update", "--update-watchdog-token")
ROLES = {
    "core": "MTCore",
    "watchdog": "Watchdog",
    "monitor": "Telegram Bot Monitor",
    "duo": "Watchdog + Telegram Bot Monitor",
}
BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def ensure(ok, why):
    if not ok:
        raise RuntimeError(why)


def members(selection):
    ensure(selection in ROLES, "Unknown installation mode")
    return PAIR if selection == "duo" else (selection,)


def session_name(key):
    return "mt-" + key if key else "mt"


def state_file(key):
    return DATA / (".guardian-state-" + key + ".json") if key else STATE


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
    ensure(role in ("core", *PAIR), "Select a single process")
    if role == "monitor":
        args = shlex.split(settings.get("BOT_CLIENT_ARGS", ""))
        ensure(
            not {"--watchdog-mode", "--no-update"}.intersection(args),
            "MTCore flags in BOT_CLIENT_ARGS",
        )
        return args
    args = shlex.split(settings.get("MT_CORE_ARGS", ""))
    ensure(("--watchdog-mode" in args) == (role == "watchdog"), "Role conflicts with MT_CORE_ARGS")
    if role == "watchdog":
        # An unknown option in front could take the flag as its value and start a trading core.
        before = args[args.index("--watchdog-mode") - 1] if args[0] != "--watchdog-mode" else ""
        ensure(
            not before.startswith("--") or "=" in before or before in FLAGS,
            "Put --watchdog-mode first in MT_CORE_ARGS",
        )
    if settings.get("MT_ROLE") == "duo":
        ensure(
            role == "watchdog" and "--no-update" in args, "Duo requires Watchdog with --no-update"
        )
    return args


def binary(settings, role):
    root = Path(settings["MT_CORE_DIR"])
    ensure(root.is_absolute(), "MT_CORE_DIR must be absolute")
    return root / ("BotClient/BotClient" if role == "monitor" else "MTCore")


def lock():
    f = (DATA / ".guardian.lock").open("a")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def read_state(key=None):
    path = state_file(key)
    state = json.loads(path.read_text()) if path.exists() else {}
    ensure(
        isinstance(state, dict)
        and ("running" not in state or isinstance(state["running"], dict))
        and isinstance(state.get("restarts", []), list),
        "Invalid Guardian state",
    )
    return state


def save(state, key=None):
    write_private(state_file(key), json.dumps(state) + "\n")


def processes(role=None):
    """All MoonTrader processes, or only those running the program of one role."""
    names = {None: (b"MTCore", b"BotClient"), "monitor": (b"BotClient",)}.get(role, (b"MTCore",))
    result = []
    for p in Path("/proc").glob("[0-9]*/comm"):
        try:
            if p.read_bytes().strip() in names:
                pid = int(p.parent.name)
                if health.identity(pid)[1] not in ("X", "Z"):
                    result.append(pid)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return result


def command_line(pid):
    raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    return [arg.decode("utf-8", "replace") for arg in raw.split(b"\0")[:-1]]


def waits_for(args, pid):
    # A second restart may append a new pair to the previous command line.
    # Only the last one identifies the immediate predecessor.
    for i in range(len(args) - 1, 0, -1):
        if args[i] == "--wait4pid":
            return args[i + 1:i + 2] == [str(pid)]
        if args[i].startswith("--wait4pid="):
            return args[i] == f"--wait4pid={pid}"
    return False


def server(key=None):
    """Each process of the pair has its own tmux server."""
    return [*TMUX[:2], TMUX[2] + ("-" + key if key else ""), *TMUX[3:]]


def tmux(*args, check=True, key=None):
    return subprocess.run(
        server(key) + list(args), capture_output=True, check=check, timeout=10, text=True
    )


def server_pid(key=None):
    """PID of a tmux server that is ready for a launch, or an empty string."""
    result = tmux("list-sessions", "-F", "#{session_name} #{pid}", check=False, key=key)
    rows = [row.split() for row in result.stdout.splitlines()]
    return next((row[1] for row in rows if row[0] == "base"), "")


def panes(key=None):
    result = tmux(
        "list-panes", "-a", "-F", "#{session_name} #{pane_id} #{pane_pid}", check=False, key=key
    )
    rows = [row.split() for row in result.stdout.splitlines()]
    return [(row[1], row[2]) for row in rows if len(row) == 3 and row[0] == session_name(key)]


def pane(key=None):
    return next((pid for _, pid in panes(key)), "")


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


def deliver(token, chat, text):
    try:
        data = urllib.parse.urlencode(dict(chat_id=chat, text=text)).encode()
        url = "https://api.telegram.org/bot" + token + "/sendMessage"
        with urllib.request.build_opener(NoRedirect()).open(url, data, timeout=5) as r:
            ensure(json.load(r).get("ok"), "Telegram error")
        return True
    except Exception:
        # Even the exception text can contain the token.
        print("Telegram delivery failed", flush=True)
        return False


def outbox():
    return DATA / ".guardian-alerts.json"


def undelivered():
    try:
        rows = json.loads(outbox().read_text())
        return [(float(t), str(chat), str(text)) for t, chat, text in rows]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError):
        print("Alert queue unreadable, starting a new one", flush=True)
        return []


def store(rows):
    write_private(outbox(), json.dumps(rows[-50:]) + "\n")


def notify(settings, event):
    print(event, flush=True)
    token = settings.get("TG_API_TOKEN")
    if not token or event.startswith("INFO "):
        return
    if not re.fullmatch(r"[0-9]+:[\w-]+", token):
        print("Invalid Guardian notification token", flush=True)
        return
    text = settings.get("MT_CORE_SERVER_NAME", "MoonTrader") + " " + event
    failed = [
        (time.time(), chat, text)
        for chat in settings.get("TG_CHAT_ID", "").split()
        if not deliver(token, chat, text)
    ]
    if failed:
        store(undelivered() + failed)


def retry_alerts(settings, limit=3):
    """Resend stored alerts, a few per call so that monitoring is never blocked for long."""
    rows = undelivered()
    token = settings.get("TG_API_TOKEN", "")
    if not rows or not re.fullmatch(r"[0-9]+:[\w-]+", token):
        return
    keep = []
    for n, (since, chat, text) in enumerate(rows):
        if time.time() - since > 86400:
            print("Alert dropped after 24 hours / " + text, flush=True)
        elif n >= limit or not deliver(
            token, chat, text + time.strftime(" / delayed, event at %H:%M UTC", time.gmtime(since))
        ):
            keep.append((since, chat, text))
    store(keep[limit:] + keep[:limit] if len(keep) > limit else keep)


class Guardian:
    def __init__(self, role, selection=None):
        self.role = role
        self.settings = parse_settings(SETTINGS.read_text())
        self.selection = selection or role
        ensure(role in members(self.selection), "Role is not installed")
        self.key = role if self.selection == "duo" else None
        ensure((self.settings.get("MT_ROLE") == "duo") == bool(self.key), "Duo settings mismatch")
        ensure(self.settings.get("MT_ROLE", self.selection) == self.selection, "Mode mismatch")
        self.args = arguments(self.settings, role)
        self.exe = binary(self.settings, role)
        self.tracking = None
        self.conflict = False
        self.stopped = False
        self.slow = False
        self.waiting = 0

    def matches(self, rec):
        try:
            pid = rec["pid"]
            return (
                rec["role"] == self.role
                and self.alive(rec)
                and self.same_program(pid)
                # A process that restarted itself has left the tmux pane.
                and (bool(rec.get("adopted")) or str(pid) in [p for _, p in panes(self.key)])
            )
        except (OSError, KeyError, TypeError, ValueError):
            return False

    def alive(self, rec):
        try:
            start, status = health.identity(rec["pid"])
            return rec["boot"] == BOOT and start == rec["start"] and status not in ("X", "Z")
        except (OSError, KeyError, TypeError, ValueError):
            return False

    def same_program(self, pid):
        p = Path("/proc") / str(pid)
        return p.stat().st_uid == os.getuid() and (p / "exe").samefile(self.exe)

    def relevant_pids(self):
        # A stray copy of one program must not block the other half of the pair.
        return processes(self.role if self.key else None)

    def successor(self, rec):
        """MTCore restarts itself as a new process with --wait4pid <old pid>."""
        if self.role == "monitor" or rec.get("boot") != BOOT or rec.get("role") != self.role:
            return None
        found = []
        for pid in self.relevant_pids():
            try:
                if (
                    pid != rec["pid"]
                    and waits_for(command_line(pid), rec["pid"])
                    and health.identity(pid)[0] >= rec["start"]
                    and self.same_program(pid)
                ):
                    found.append(pid)
            except (OSError, KeyError, ValueError):
                continue
        return found[0] if len(found) == 1 else None

    def adopt(self, state):
        """Follow a finished self-restart. Never adopt a process running in another mode."""
        rec = state.get("running")
        if not rec or self.alive(rec):
            return []
        pid = self.successor(rec)
        if not pid:
            return []
        if ("--watchdog-mode" in command_line(pid)) != (self.role == "watchdog"):
            if self.conflict:
                return []
            self.conflict = True
            return [
                f"WARN MTCore restarted itself in another mode, PID {pid}."
                " It may be a TRADING CORE. Check it now."
            ]
        new = dict(pid=pid, start=health.identity(pid)[0], boot=BOOT, role=self.role)
        new.update(since=rec["since"], adopted=True)
        if "stopping" in rec:
            new["stopping"] = rec["stopping"]
        state["running"] = new
        save(state, self.key)
        return [f"WARN MTCore restarted itself, PID {pid}. Monitoring continues, console is lost."]

    def start(self, state, auto=False, no_update=False):
        ensure(
            not self.relevant_pids() and not pane(self.key),
            "Existing process or occupied tmux session",
        )
        host = server_pid(self.key)
        ensure(host, "Check the moontrader-session service")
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
        # Upstream allows a manual plain MoonTrader launch. The settings file
        # controls supervised restarts. Watchdog never drops its mode flags.
        if (not auto and not no_update and self.role == "core"
                and self.settings.get("MT_MANUAL_CORE") == "plain" and args == ["--no-update"]):
            args = []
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
            session_name(self.key),
            "-n",
            self.exe.name,
            "-c",
            str(self.exe.parent),
            command,
            key=self.key,
        )
        for _ in range(60):
            pid = pane(self.key)
            if pid.isdigit():
                pid = int(pid)
                try:
                    record = dict(
                        pid=pid,
                        start=health.identity(pid)[0],
                        boot=BOOT,
                        role=self.role,
                        since=since,
                        server=host,
                    )
                    if self.matches(record):
                        state["running"] = record
                        save(state, self.key)
                        return
                except (ProcessLookupError, FileNotFoundError):
                    pass
            time.sleep(0.1)
        raise RuntimeError("Launch not confirmed. Inspect MoonTrader --status before retrying.")

    def stop(self, state):
        for event in self.adopt(state):
            print(event)
        rec = state.get("running")
        ensure(rec, "No owned process to stop")
        if not self.alive(rec) and not self.relevant_pids():
            state.pop("running")
            save(state, self.key)
            print("Already stopped. Automatic start is off.")
            return
        ensure(self.matches(rec), "Running process is not the one started by MoonTrader")
        # Disarm first. The record stays until the process has really exited.
        rec["stopping"] = time.time()
        save(state, self.key)
        if rec.get("adopted"):
            os.kill(rec["pid"], signal.SIGINT)
        else:
            target = next(i for i, p in panes(self.key) if p == str(rec["pid"]))
            tmux("send-keys", "-t", target, "C-c", key=self.key)
        print("Stop requested. Check MoonTrader --status.")

    def step(self):
        state = read_state(self.key)
        rec = state.get("running")
        if not rec:
            return []
        ensure(not self.key or rec.get("role") == self.role, "Invalid role in saved state")
        events = self.adopt(state)
        if events:
            return events
        pids = self.relevant_pids()
        if rec.get("stopping"):
            if self.alive(rec):
                late = time.time() - rec["stopping"] >= 60
                if late and not self.slow:
                    self.slow = True
                    return [
                        "WARN still stopping after 60 seconds. Inspect --attach, repeat --stop."
                    ]
                return []
            self.slow = False
            state.pop("running")
            save(state, self.key)
            return ["INFO stopped by operator"]
        if pids:
            if self.alive(rec) and len(pids) == 2 and self.successor(rec):
                return []  # self-restart in progress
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
        self.conflict = False
        if pane(self.key) == str(rec.get("pid")):
            return []  # tmux has not collected the exited process yet
        host = server_pid(self.key)
        if not host:
            # systemd restarts the tmux server. Keep the record and launch when it is back.
            self.waiting += 1
            return ["WARN tmux server is down, launch postponed"] if self.waiting == 10 else []
        self.waiting = 0
        if pane(self.key):
            # Extra panes opened by the operator survive the application. Free the name, kill nothing.
            name = f"{session_name(self.key)}-old-{int(time.time())}"
            tmux("rename-session", "-t", "=" + session_name(self.key), name, key=self.key)
        state.pop("running")
        save(state, self.key)  # no repeated launch on ambiguous exit or failed start
        reboot = BOOT != rec["boot"]
        crashed = not reboot and marker(rec)
        # BotClient can exit without a crash marker (including SIGKILL/OOM).
        # Only recover a previously managed process, after the explicit stop,
        # ownership, conflict and stale-pane checks above. Keep core conservative.
        if not (reboot or crashed or self.role in ("watchdog", "monitor")):
            return ["WARN process ended without crash marker. Manual start required."]
        history = allowed(state.get("restarts", []), time.time())
        if len(history) >= 3:
            return ["WARN restart limit reached (3/600s). The process is OFF."]
        state["restarts"] = history + [time.time()]
        save(state, self.key)
        try:
            self.start(state, auto=True)
        except (RuntimeError, subprocess.SubprocessError, OSError, KeyError):
            return ["WARN automatic start failed. Check the console and settings before starting manually."]
        if reboot:
            return ["START after reboot"]
        cause = "crash marker" if crashed else "unexpected exit"
        pid = state.get("running", {}).get("pid", "?")
        return [f"RESTART after {cause}. Attempt {len(history) + 1}/3, PID {pid}"]

    def status(self):
        rec = read_state(self.key).get("running")
        if rec and self.matches(rec):
            conflict = self.relevant_pids() != [rec["pid"]]
            print(
                ROLES[self.role],
                "managed PID",
                rec["pid"],
                "(stopping)" if rec.get("stopping") else "",
                "(no console)" if rec.get("adopted") else "",
                "(conflict)" if conflict else "",
            )
        elif pane(self.key) or self.relevant_pids():
            print(ROLES[self.role], "unmanaged or conflict")
        else:
            print(ROLES[self.role], "stopped" if not rec else "not running, pending check")


def watch(guards):
    failed = set()
    for guard in guards:
        notify(guard.settings, "INFO Guardian active / " + ROLES[guard.role])
    cycle = 0
    while True:
        cycle += 1
        pending = []
        for guard in guards:
            try:
                with lock():
                    events = guard.step()
                if guard.role in failed:
                    failed.remove(guard.role)
                    events.insert(0, "CLEAR Guardian check")
            except (FileNotFoundError, ProcessLookupError):
                continue
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                RuntimeError,
                subprocess.SubprocessError,
            ):
                events = [] if guard.role in failed else ["WARN Guardian check failed"]
                failed.add(guard.role)
            for event in events:
                # Keep INFO first so informational heartbeats never trigger Telegram.
                pending.append((guard.settings, event + " / " + ROLES[guard.role]))
        for settings, event in pending:
            notify(settings, event)
        if cycle % 10 == 0:
            retry_alerts(guards[0].settings)
        time.sleep(3)


def main():
    parser = argparse.ArgumentParser(description="MoonTrader controller")
    parser.add_argument("target", nargs="?", choices=("core", *PAIR))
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
    selection = meta["role"]
    roles = members(selection)
    if a.target:
        ensure(not a.watch and a.target in roles, "Target is not available in this mode")
        roles = (a.target,)
    if len(roles) > 1 and not (a.status or a.watch):
        parser.error(
            "Choose MoonTrader watchdog or MoonTrader monitor. Use MoonTrader --status for both."
        )
    guards = [Guardian(role, selection) for role in roles]
    if a.watch:
        watch(guards)
        return
    with lock():
        if a.status:
            for guard in guards:
                guard.status()
            return
        guard = guards[0]
        state = read_state(guard.key)
        if a.stop:
            guard.stop(state)
            return
        if not a.attach:
            guard.start(state, no_update=a.no_update)
        ensure(
            not state.get("running", {}).get("adopted"),
            "MTCore restarted itself and has no console. Use --stop, then start it again.",
        )
        ensure(guard.matches(state.get("running", {})), "No verified MoonTrader session")
    if sys.stdin.isatty():
        os.execv(
            TMUX[0], server(guard.key) + ["attach-session", "-t", "=" + session_name(guard.key)]
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as e:
        sys.exit(str(e) if isinstance(e, RuntimeError) else "Guardian error: " + type(e).__name__)
