#!/usr/bin/python3 -I
"""Run a single MoonTrader role or the Watchdog and BotClient pair. Runs as the installation owner."""

import argparse
import fcntl
import hashlib
import json
import os
import pwd
import queue
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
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


# Guardian 05. Notification handlers only.

_SUFFIX = {"core": "MTCore", "watchdog": "Watchdog", "monitor": "Telegram Bot Monitor"}

_EXACT = {
    "WARN NO_HEARTBEAT_OBSERVED": "no_hb",
    "CLEAR NO_HEARTBEAT_OBSERVED": "first",
    "INFO FIRST_HEARTBEAT": "first",
    "WARN HEARTBEAT_STALE": "stale",
    "CLEAR HEARTBEAT_STALE": "fresh",
    "WARN PROCESS_STOPPED": "pause",
    "CLEAR PROCESS_STOPPED": "resume",
    "WARN LOG_UNAVAILABLE": "log_fault",
    "CLEAR LOG_UNAVAILABLE": "log_ok",
    "WARN LOG_GAP": "quiet",
    "WARN UNHANDLED_162": "quiet",
    "WARN Guardian check failed": "check_failed",
    "CLEAR Guardian check": "check_ok",
    "INFO stopped by operator": "stop",
    "WARN still stopping after 60 seconds. Inspect --attach, repeat --stop.": "slow_stop",
    "WARN unmanaged or multiple processes. Automatic start blocked.": "conflict",
    "WARN process or session conflict. Automatic start blocked.": "conflict",
    "WARN Unexpected Watchdog mode. Automatic start blocked.": "mode",
    "WARN invalid managed core record. Manual start required.": "bad_state",
    "WARN tmux server is down, launch postponed": "session",
    "WARN process ended without crash marker. Manual start required.": "manual",
    "WARN restart limit reached (3/600s). The process is OFF.": "manual",
    "WARN automatic start failed. Check the console and settings before starting manually.": "manual",
    "WARN restart limit 3/600s, process down. Retry pending.": "limit",
    "START after reboot": "boot",
}

# The REBOOT cause can also appear on failures. Only a start or recovery
# attempt gets the boot classification. A blocked start remains actionable.
_CAUSE = r"(CRASH_MARKER|UNMARKED_EXIT|REBOOT)"
_CORE_RECOVERY = re.compile(r"INFO RECOVERY " + _CAUSE + r"(?: old_pid=\d+ attempt=\d+/\d+)?")
_CORE_START = re.compile(
    r"(?:RESTART|START after reboot) / " + _CAUSE + r"(?: old_pid=\d+ / attempt=\d+/\d+ PID=\d+)?"
)
_CORE_WARNING = re.compile(r"WARN " + _CAUSE + r" old_pid=\d+ / (.+)")
_REASON = {
    "process or session conflict, recovery blocked": "conflict",
    "no saved default profile. Manual start required to finish setup.": "profile",
    "restart limit 3/600s, waiting for a free attempt": "limit",
}
_DUO_START = re.compile(
    r"RESTART after (unexpected exit|crash marker|reboot)"
    r"(?:\. Attempt \d+/\d+, PID \d+(?:\. Verify connections\.)?)?"
)
_SETUP = {
    "watchdog": re.compile(r"WARN NEEDS_WATCHDOG_(?:NAME|TOKEN)(?: / MoonTrader watchdog --attach)?"),
    "monitor": re.compile(r"WARN (?:NEEDS_BOT_TOKEN|NEEDS_CHAT_ID|BOT_PROMPT_OBSCURED)"
                          r"(?: / MoonTrader monitor --attach)?"),
}


def classify(role: str, raw: str) -> str:
    """Map one event with or without the trailing Guardian role suffix."""
    if role not in _SUFFIX:
        raise ValueError("Unsupported Guardian role")
    line = raw.strip()
    head, sep, suffix = line.rpartition(" / ")
    if sep and suffix in _SUFFIX.values():
        if suffix != _SUFFIX[role]:
            return "quiet"  # Never close or open a different role's incident.
        line = head

    if line in _EXACT:
        return _EXACT[line]

    match = _CORE_RECOVERY.fullmatch(line) or _CORE_START.fullmatch(line)
    if match:
        return "boot" if match[1] == "REBOOT" else "exit"
    match = _DUO_START.fullmatch(line)
    if match:
        return "boot" if match[1] == "reboot" else "exit"
    match = _CORE_WARNING.fullmatch(line)
    if match:
        reason = match[2]
        if re.fullmatch(r"automatic start failed \d+/\d+ \(\w+\)", reason):
            return "retry"
        return _REASON.get(reason, "unknown")

    if role in _SETUP and _SETUP[role].fullmatch(line):
        return "setup"
    if re.fullmatch(r"WARN launch failed, retry pending\. \w+", line):
        return "retry"
    if re.fullmatch(r"WARN MTCore restarted itself in another mode, PID \d+\."
                    r" It may be a TRADING CORE\. Check it now\.", line):
        return "mode"
    if re.fullmatch(r"WARN MTCore restarted itself, PID \d+\. Monitoring continues, console is lost\.", line):
        return "console"
    if re.fullmatch(r"WARN process ended without crash marker\. UNMARKED_EXIT old_pid=\d+", line):
        return "quiet"  # A separate INFO RECOVERY/hold event follows this journal entry.

    # Unknown CLEAR, normal INFO, queue diagnostics and unrelated log rows
    # are not a signal that an application has recovered.
    return "unknown" if re.match(r"(?:WARN|ERROR)\b", line) else "quiet"


NAMES = {"core": "MTCore", "watchdog": "Watchdog", "monitor": "BotClient"}
TEXT = {
    "no_hb": "🔘 {} no heartbeat yet",
    "works": "🟢 {} works",
    "stale": "🔴 {} inactive for 95 seconds",
    "back": "🟢 {} back to work",
    "exit": "🔴 {} stopped",
    "manual": "🔴 {} needs a manual start",
    "slow_stop": "🟠 {} is still stopping",
    "conflict": "🔴 Check {} processes",
    "mode": "🔴 Check {} mode now",
    "wd_mode": "🔴 Check Watchdog mode",
    "console": "🟠 {} console unavailable",
    "bad_state": "🔴 Check {} startup",
    "profile": "🔴 {} needs a profile",
    "session": "🔴 {} session unavailable",
    "pause": "🔴 {} paused",
    "check_failed": "🔴 Guardian cannot check {}",
    "check_ok": "🟢 Guardian checks resumed",
    "log_fault": "🟠 Cannot check {} heartbeat",
    "log_ok": "🟢 {} monitoring restored",
    "unknown": "🟠 Check {} in Guardian",
    "wd_setup": "🟠 Watchdog needs a profile",
    "setup": "🟠 Finish BotClient setup",
    "verify_bot": "🟠 Check BotClient in Telegram",
    "resolved": "🟠 {} outage resolved",
}

@dataclass(frozen=True)
class Sample:
    role: str
    events: tuple = ()
    # Unique (boot, pid, start_ticks). None means no verified running process.
    identity: tuple = None
    started: float = None
    # Timestamp of a real, distinct heartbeat for this identity, not a log label.
    beat: float = None
    # These are verified observations. Absence of a PID alone is not an exit.
    lost: bool = False
    stopped: bool = False
    # Explicitly cleared independent conditions, e.g. ('conflict', 'setup').
    cleared: tuple = ()
    # BOT only: confirmed ready for a manual /help test, never inferred from PID.
    bot_setup_complete: bool = False
    # Suppress automatic wizard notifications while a human is configuring it.
    wizard: bool = False

@dataclass(frozen=True)
class Delivery:
    recipient: str
    text: str
    refs: tuple  # role, issue, revision


class Alerts:
    def __init__(self, host, recipients=("test",)):
        if not host or any(ord(c)<32 for c in host):
            raise ValueError("invalid server name")
        ids=list(dict.fromkeys(recipients))
        if not ids or not all(isinstance(x,str) and x for x in ids):
            raise ValueError("invalid test recipients")
        self.data=dict(version=1,host=host,seq=0,roles={},boxes={i:{} for i in ids},wait={})
        self.observed=set()
        self.verified=set()
        self.live_beats={}  # Evidence observed since this instance was created.
        self.now=None

    def _enqueue(self, role, issue, codes):
        self.data["seq"]+=1
        rev=self.data["seq"]
        key=role+"/"+issue
        for dest,box in self.data["boxes"].items():
            box.pop(key,None)
            if codes.get(dest):box[key]=[rev,codes[dest]]
        return rev

    def _open(self,role,issue,code):
        opened=self.data["roles"][role]["open"]
        prior=opened.get(issue)
        if prior and prior['code']==code:return
        rev=self._enqueue(role,issue,{k:code for k in self.data["boxes"]})
        opened[issue]=dict(code=code,rev=rev,seen=prior["seen"] if prior else [])

    def _close(self,role,issue,code=None,missed=None):
        opened=self.data["roles"][role]["open"]
        prior=opened.pop(issue,None)
        self._enqueue(role,issue,{} if not prior else {
            k:code if k in prior['seen'] else missed for k in self.data["boxes"]
        })

    def _sample(self,s):
        role=s.role
        if role not in NAMES:raise ValueError("unknown role")
        st=self.data["roles"].setdefault(role,dict(open={},identity=None,last=None,count=0,stable=False))
        opened=st['open']
        items=[(raw,classify(role,raw)) for raw in s.events]
        flags={k for _,k in items}
        now=self.now
        if 'check_failed' in flags:self._open(role,'check_failed','check_failed')
        elif 'check_ok' in flags and 'check_failed' in opened:
            self._close(role,'check_failed','check_ok')
        # A controlled stop disarms process notifications but not the monitor itself.
        if s.stopped or 'stop' in flags:
            for key in list(opened):
                if key!='check_failed':self._close(role,key)
            for box in self.data["boxes"].values():
                for key in list(box):
                    if key.startswith(role+'/') and key!=role+'/check_failed':del box[key]
            # Old pause/log barriers must not disarm monitoring of a later manual start.
            self.live_beats.pop(role,None)
            st.clear()
            st.update(open=opened,identity=None,count=0,last=None,stable=False)
            return
        if s.wizard and 'setup' in opened:
            for box in self.data['boxes'].values():
                box.pop(role+'/setup',None)
        for issue in s.cleared:
            if issue not in ('outage','check_failed','log_fault') and issue in opened:
                self._close(role,issue)
        for key in ('mode','bad_state','profile','conflict','console','slow_stop','setup'):
            if key not in flags or (key=='setup' and s.wizard):continue
            code=key
            if key=='setup' and role=='watchdog':code='wd_setup'
            if key=='mode' and any('Unexpected Watchdog mode' in r for r,_ in items):code='wd_mode'
            self._open(role,key,code)
        for raw,kind in items:
            if kind=='unknown':
                # Never place arbitrary original text or even its arguments in the outbox.
                tag=hashlib.sha256(raw.split(' / ',1)[0].split('=',1)[0].encode()).hexdigest()[:16]
                self._open(role,'unknown-'+tag,'unknown')
        old_identity=st['identity']
        ident=list(s.identity) if s.identity is not None else None
        if ident is not None:
            if len(ident)!=3 or s.started is None or s.started>now:raise ValueError('bad identity/time')
            if ident!=old_identity:
                self.live_beats.pop(role,None)
                st.update(identity=ident,started=s.started,count=0,last=None,stamp=None)
                if old_identity and 'outage' in opened:st['stable']=True
                # Positive messages waiting in the outbox described an older PID.
                # A replacement must pass the same stability gate as a restart.
                if old_identity and any(k.startswith(role+'/') and v[1] in ('works','back','resolved','log_ok')
                                        for box in self.data['boxes'].values() for k,v in box.items()):
                    st['recheck']=True
            elif s.started!=st['started']:raise ValueError('inconsistent process start')
        outage=opened.get('outage',{}).get('code')
        if s.lost or flags.intersection(('exit','limit','retry','manual')):
            # An actual exit supersedes a pending warning or clearance about
            # log access. Its eventual recovery covers both conditions.
            if 'log_fault' in opened:
                self._close(role,'log_fault')
            for box in self.data['boxes'].values():
                box.pop(role+'/log_fault',None)
            st['stable']=True
            if 'manual' in flags:self._open(role,'outage','manual')
            elif outage not in ('exit','manual'):self._open(role,'outage','exit')
            # A confirmed loss cannot recover from cached evidence for the
            # same identity. A restart can also supply a *new* verified PID.
            if ident is None or (s.lost and ident==old_identity):
                st.update(count=0,last=None)
                if old_identity:st['dead']=old_identity
        if 'session' in flags and 'outage' not in opened:
            self._open(role,'outage','session')
            st['stable']=True
        if 'pause' in flags:
            self._open(role,'outage','pause')
            st['paused']=True
            st['after']=now
        elif 'resume' in flags:
            st['paused']=False
            st['after']=now
        if ident is not None and ident!=old_identity:st['paused']=False if 'pause' not in flags else True
        if role!='monitor':
            if 'log_fault' in flags:
                st['blind']=True
                st['after']=now
                if 'outage' not in opened:self._open(role,'log_fault','log_fault')
            elif ('log_ok' in flags or
                  (ident is not None and ident!=st.get('dead') and s.beat is not None
                   and s.started<=s.beat<=now and now-s.beat<95 and s.beat>st.get('after',-1))):
                # A restarted observer may not repeat the edge-triggered CLEAR.
                st['blind']=False
        if ident is None or ident==st.get('dead') or st.get('paused') or st.get('blind'):return
        if 'setup' in opened and 'setup' not in flags:
            if ((role=='monitor' and s.bot_setup_complete) or
                (role=='watchdog' and s.beat is not None and
                 s.started<=s.beat<=now and now-s.beat<95 and s.beat>st.get('after',-1))):
                self._close(role,'setup')
        if any(k in opened for k in ('check_failed','conflict','profile','mode','bad_state','setup','slow_stop')):return
        if role=='monitor':
            if s.bot_setup_complete:
                self.verified.add(role)
                if 'outage' in opened:
                    self._close(role,'outage','verify_bot','verify_bot')
                    st['stable']=False
            return
        # Even two different log labels in one poll can mean the same heartbeat.
        last=st['last']
        if s.beat is not None and s.started<=s.beat<=now and s.beat>st.get('after',-1) and (last is None or s.beat>last):
            st['last']=s.beat
            st['count']+=1
        last=st['last']
        reliable=(last is not None and last>st.get('after',-1) and 0<=now-last<95)
        if reliable and s.beat is not None and s.beat==last:
            self.live_beats[role]=last
        if st.get('recheck') and now-s.started>=120 and st['count']>=2:
            st.pop('recheck')
        if reliable and not st.get('recheck') and self.live_beats.get(role)==last:
            self.verified.add(role)
        if 'log_fault' in opened:
            missing = (last is None and now-s.started>=120)
            stale = (last is not None and now-last>=95)
            if not reliable and (missing or stale):
                self._close(role,'log_fault')
            else:
                if not reliable or s.beat is None or role not in self.verified:return
                self._close(role,'log_fault',None if 'outage' in opened else 'log_ok')
        if 'outage' not in opened:
            if last is None and (now-s.started>=120 or 'no_hb' in flags):
                self._open(role,'outage','no_hb')
            elif not reliable and (last is not None or 'stale' in flags):
                self._open(role,'outage','stale')
        if not reliable or role not in self.verified or 'outage' not in opened:return
        if st['stable'] and (now-s.started<120 or st['count']<2):return
        code='works' if opened['outage']['code']=='no_hb' and not st['stable'] else 'back'
        self._close(role,'outage',code,'resolved')
        st['stable']=False

    def step(self,now,*samples):
        if self.now is not None and now<self.now:raise ValueError("clock went backwards")
        if len(set(s.role for s in samples))!=len(samples):raise ValueError("one observation per role")
        self.now=now
        self.observed=set()
        self.verified=set()
        for sample in samples:
            self._sample(sample)
            self.observed.add(sample.role)
        return self.pending()

    def pending(self):
        deliveries=[]
        for dest,box in self.data["boxes"].items():
            if self.now is None or self.data['wait'].get(dest,[0,0])[0]>self.now:continue
            refs=[];lines=[]
            for key,(rev,code) in sorted(box.items(),key=lambda x:x[1][0]):
                role,issue=key.split('/',1)
                if role not in self.observed:continue
                # A deferred positive status must still be true when the
                # recipient becomes available, including after a reload.
                if code in ('works','back','log_ok','resolved','verify_bot') and role not in self.verified:
                    continue
                if code in ('stale','no_hb') and role in self.verified:
                    # A new PID may already emit heartbeats, but is still
                    # waiting for the post-restart stability window.
                    continue
                line=TEXT[code].format(NAMES[role])
                if line not in lines:lines.append(line)
                refs.append((role,issue,rev))
            if lines:deliveries.append(Delivery(dest,'\n'.join([self.data['host'],*lines]),tuple(refs)))
        return deliveries

    def finish(self,delivery,ok=True,retry_after=0):
        """Only acknowledge a still-current revision for this recipient."""
        dest=delivery.recipient
        box=self.data['boxes'][dest]
        current=False
        for role,issue,rev in delivery.refs:
            key=role+'/'+issue
            if box.get(key,[None])[0]!=rev:continue
            current=True
            if not ok:continue
            del box[key]
            tracked=self.data['roles'][role]['open'].get(issue)
            if tracked and tracked['rev']==rev and dest not in tracked['seen']:
                tracked['seen'].append(dest)
        if not current and (ok or not retry_after):return
        if ok:self.data['wait'].pop(dest,None)
        else:
            tries=self.data['wait'].get(dest,[0,0])[1]
            delay=max(retry_after,min(300,5*2**min(tries,6)))
            self.data['wait'][dest]=[self.now+delay,tries+1]


# Telegram delivery and incident state are independent of restart bookkeeping.


def deliver(token, chat, text):
    """No token, destination, response or exception details in the journal."""
    try:
        body = urllib.parse.urlencode(dict(chat_id=chat, text=text)).encode()
        url = "https://api.telegram.org/bot" + token + "/sendMessage"
        try:
            response = urllib.request.build_opener(NoRedirect()).open(url, body, timeout=5)
        except urllib.error.HTTPError as err:
            with err:
                if err.code != 429:
                    return False, 0
                result = json.loads(err.read(65536))
        else:
            with response:
                result = json.loads(response.read(65536))
                if result.get("ok") is True:
                    return True, 0
        delay = result.get("parameters", {}).get("retry_after", 0)
        return False, delay if type(delay) is int and 0 <= delay < 2**31 else 0
    except Exception:
        return False, 0


def _bot_profile_exists():
    profile = HOME / ".config/bot-client/data/default.profile"
    try:
        info = profile.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_size > 0 and profile.resolve(strict=True) == profile)
    except (OSError, RuntimeError):
        return False


def _duo_setup_active():
    # A leftover input file is not proof of an active wizard.
    entry = os.fsencode(Path(__file__).with_name("firstboot.py"))
    allowed = ([b"/usr/bin/python3", b"-IB", b"-u", entry, b"--finish"],
               [b"/usr/bin/python3", b"-IB", b"-u", entry, b"--prepare"],
               [b"/usr/bin/python3", b"-I", b"-B", b"-u", entry, b"--duo"])
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc.stat().st_uid == os.getuid()
                    and (proc / "comm").read_bytes().strip().startswith(b"python")
                    and (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0") in allowed):
                return True
        except OSError:
            continue
    return False


class Notices:
    """Only the observer thread owns state. Workers receive immutable messages."""
    def __init__(self, settings):
        self.token = settings.get("TG_API_TOKEN", "")
        self.chats = {}
        self.answers = queue.SimpleQueue()
        self.busy = set()
        self.last_saved = None
        self.save_error = False
        self.path = DATA / ".guardian-notices-v1.json"
        if not self.token:
            return
        if not re.fullmatch(r"[0-9]+:[\w-]+", self.token):
            print("Invalid Guardian notification token", flush=True)
            return
        host = settings.get("MT_CORE_SERVER_NAME") or "MoonTrader"
        owner = self.token.partition(":")[0]
        for chat in settings.get("TG_CHAT_ID", "").split():
            key = hashlib.sha256((owner + "\0" + chat).encode()).hexdigest()
            self.chats[key] = chat
        if not self.chats:
            print("Guardian notification recipient missing", flush=True)
            return
        self.engine = Alerts(host, self.chats)
        self.engine.data["boot"] = BOOT
        self._restore(host)

    def _restore(self, host):
        try:
            info = self.path.lstat()
            ensure(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                   and info.st_nlink == 1 and not info.st_mode & 0o077 and info.st_size < 1048576,
                   "Notice file attributes")
            raw = self.path.read_text()
            d = json.loads(raw)
            ensure(d["version"] == 1 and d["host"] == host and isinstance(d["seq"], int)
                   and isinstance(d["wait"], dict) and isinstance(d["boxes"], dict)
                   and isinstance(d["roles"], dict), "Notice file header")
            for role, state in d["roles"].items():
                ensure(role in NAMES and isinstance(state["open"], dict)
                       and type(state["count"]) is int and type(state["stable"]) is bool,
                       "Notice role")
                for issue in state["open"].values():
                    ensure(issue["code"] in TEXT and isinstance(issue["seen"], list)
                           and type(issue["rev"]) is int, "Notice status")
                ident = state["identity"]
                if ident is not None:
                    ensure(isinstance(ident, list) and len(ident) == 3 and
                           isinstance(state["started"], (int, float)), "Notice identity")
                for field in ("after", "last"):
                    ensure(state.get(field) is None or isinstance(state[field], (int, float)), "Notice time")
            for box in d["boxes"].values():
                for key, (rev, code) in box.items():
                    role, _ = key.split("/", 1)
                    ensure(role in d["roles"] and type(rev) is int and code in TEXT, "Notice delivery")
            for when, tries in d["wait"].values():
                ensure(isinstance(when, (int, float)) and type(tries) is int and tries >= 0, "Notice retry")
            d["boxes"] = {key: d["boxes"].get(key, {}) for key in self.chats}
            d["wait"] = {key: value for key, value in d["wait"].items() if key in self.chats}
            for role, state in d["roles"].items():
                for name, issue in state["open"].items():
                    issue["seen"] = [key for key in issue["seen"] if key in self.chats]
                    for dest, box in d["boxes"].items():
                        if dest not in issue["seen"]:
                            box.setdefault(role + "/" + name, [issue["rev"], issue["code"]])
            if d.get("boot") != BOOT:
                d.update(boot=BOOT, wait={})
                for state in d["roles"].values():
                    state.update(last=None, count=0)
                    state.pop("after", None)
                for box in d["boxes"].values():
                    for key, (_, code) in list(box.items()):
                        if code in ("works", "back", "log_ok", "check_ok", "resolved", "verify_bot"):
                            del box[key]
            self.engine.data = d
            self.last_saved = raw
        except FileNotFoundError:
            pass
        except Exception:
            # Keep damaged data available for inspection. Never read old raw Telegram text.
            self.save_error = True
            print("Guardian notice state unreadable, keeping it unchanged, using memory", flush=True)

    def _commit(self):
        if self.save_error:
            return
        raw = json.dumps(self.engine.data, sort_keys=True, separators=(",", ":")) + "\n"
        if self.last_saved != raw:
            try:
                write_private(self.path, raw)
                self.last_saved = raw
                if getattr(self, "write_error", False):
                    print("Guardian notice storage restored", flush=True)
                self.write_error = False
            except OSError:
                if not getattr(self, "write_error", False):
                    print("Guardian notice storage failed, using memory", flush=True)
                self.write_error = True

    def _observe(self, guard, events, now):
        role = guard.role
        st = self.engine.data["roles"].get(role, {})
        flags = list(events)
        # Duo may already have journalled the same prompt during setup.
        # Re-evaluate only on a fresh, exact match from its normal console poll.
        if any(classify(role, event) == "setup" for event in flags):
            return Sample(role, tuple(flags), wizard=_duo_setup_active())
        if getattr(guard, "_notice_confirmed_prompt", None):
            code = guard._notice_confirmed_prompt
            if classify(role, "WARN " + code) == "setup":
                return Sample(role, ("WARN " + code, *flags), wizard=_duo_setup_active())
        if not guard._notice_live:
            # An empty record after automatic OFF is not a manual stop.
            was_off = st.get("open", {}).get("outage", {}).get("code") == "manual"
            return Sample(role, tuple(flags), stopped=guard._notice_empty and not was_off)
        rec, tracker, paused = guard._notice_live
        ident = (rec["boot"], rec["pid"], rec["start"])
        same = st.get("identity") == list(ident)
        started = st["started"] if same else (tracker.start if tracker else now)
        if same and st.get("paused") and not paused and "CLEAR PROCESS_STOPPED" not in flags:
            flags.append("CLEAR PROCESS_STOPPED")
        cleared = ["conflict", "bad_state", "profile", "slow_stop", "mode"]
        if not rec.get("adopted"):
            cleared.append("console")
        ready = False
        if role == "monitor" and not paused:
            # BotClient has no MTCore heartbeat. Only suggest a manual check
            # after one stable process, never claim a Telegram connection.
            profile = _bot_profile_exists()
            ready = profile and not guard._notice_prompt and now - started >= 120
            if (not profile and not guard.key
                    and now - started >= 120 and not guard.args):
                flags.append("WARN NEEDS_BOT_TOKEN")
        if tracker and st.get("blind") and not guard.reader.fault and "CLEAR LOG_UNAVAILABLE" not in flags:
            flags.append("CLEAR LOG_UNAVAILABLE")
        # Health.last changes only for a strictly newer MTCore log timestamp.
        # Also compare the raw stamp across observer restarts and log rotation.
        beat = None
        if (tracker and not guard._notice_prompt and not guard.reader.fault and tracker.last is not None
                and tracker.stamp is not None):
            if not same or st.get("stamp") is None or tracker.stamp > st["stamp"]:
                beat = tracker.last
            elif tracker.stamp == st.get("stamp") and role in self.engine.live_beats:
                beat = st.get("last")
        return Sample(role, tuple(flags), ident, started, beat, cleared=tuple(cleared),
                      bot_setup_complete=ready)

    def _send(self, delivery):
        try:
            result = deliver(self.token, self.chats[delivery.recipient], delivery.text)
        except Exception:
            result = False, 0
        self.answers.put((delivery, result))

    def _dispatch(self, delivery):
        worker = threading.Thread(target=self._send, args=(delivery,), daemon=True,
                                  name="guardian-telegram")
        worker.start()

    def _ack(self, answer):
        item, (ok, wait) = answer
        self.busy.discard(item.recipient)
        self.engine.finish(item, ok, wait)
        if not ok:
            print("Telegram delivery failed", flush=True)

    def sleep_and_ack(self, seconds):
        # Record confirmed deliveries promptly, including between two health checks.
        deadline = time.monotonic() + seconds
        try:
            while self.busy and time.monotonic() < deadline:
                try:
                    answer = self.answers.get(timeout=max(0.0, deadline - time.monotonic()))
                except queue.Empty:
                    break
                self.engine.now = time.monotonic()
                self._ack(answer)
                self._commit()
        except Exception as exc:
            print("Guardian notification receipt failed", type(exc).__name__, flush=True)
        time.sleep(max(0.0, deadline-time.monotonic()))

    def update(self, batch, now):
        if not self.chats:
            return
        # Apply receipts before sampling. Late replies cannot acknowledge a newer revision.
        self.engine.now = now
        while True:
            try:
                answer = self.answers.get_nowait()
            except queue.Empty:
                break
            self._ack(answer)
        samples = [self._observe(guard, events, now) for guard, events in batch]
        deliveries = self.engine.step(now, *samples)
        for (guard, _), sample in zip(batch, samples):
            if guard._notice_live:
                tracker = guard._notice_live[1]
                st = self.engine.data["roles"][guard.role]
                if tracker and sample.beat is not None and st.get("last") == sample.beat:
                    st["stamp"] = tracker.stamp
        self._commit()
        for delivery in deliveries:
            if delivery.recipient in self.busy:
                continue
            self.busy.add(delivery.recipient)
            try:
                self._dispatch(delivery)
            except Exception:
                self.busy.discard(delivery.recipient)
                self.engine.finish(delivery, False)
                print("Telegram worker unavailable", flush=True)


_WD_TOKEN_PROMPT = "Enter WATCHDOG client token:"
_WD_TOKEN_HINT = "Please, enter WATCHDOG client token for this profile or just hit ENTER to generate one."


def _obscured_token(history, pid):
    """Report a displaced prompt for diagnostics only. History never authorizes input."""
    log = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}\|\d+\|INFO\|"
                     + re.escape(str(pid)) + r"\|\d+\|MTLogger\(\d+\)\.")
    for row in reversed(history.splitlines()):
        if not row.strip():
            continue
        if row.startswith("Input BotToken: "):
            message = row[len("Input BotToken: "):]
            match = log.match(message)
            return bool(match and message[match.end():].startswith("LogWorkerLoop|New log opened:"))
        if not log.match(row):
            return False
    return False


def console_line(guard,rec,unattended=False):
    """Match fixed setup prompts. Never return pane contents or submitted credentials."""
    if not guard.key or rec.get("adopted") or rec.get("stopping"):
        return "UNKNOWN",None
    key=guard.key
    def read(*args):
        return tmux(*args,key=key).stdout
    try:
        pair=panes(key)
        if len(pair)!=1 or pair[0][1]!=str(rec['pid']) or not guard.alive(rec):
            return "UNKNOWN",None
        panel=pair[0][0]
        fmt="#{pid} #{session_name} #{pane_id} #{pane_pid} #{session_attached} #{pane_in_mode} #{cursor_x} #{cursor_y}"
        info=read("display-message","-p","-t",panel,fmt).split()
        if len(info)!=8 or info[:4]!=[str(rec['server']),session_name(key),panel,str(rec['pid'])]:
            return "UNKNOWN",None
        if info[5]!="0" or (unattended and info[4]!="0"):return "UNKNOWN",None
        col,row=info[6:]
        if not col.isdigit() or not row.isdigit():return "UNKNOWN",None
        line=read("capture-pane","-p","-t",panel,"-S",row,"-E",row).rstrip(" \r\n")
        if key=="watchdog" and line=="Profile name:" and int(col) in (13,14):
            if unattended:
                heading=read("capture-pane","-p","-t",panel,"-S","0","-E",row)
                if "WATCHDOG profile" not in heading.replace("\n",""):return "UNKNOWN",None
            return "NEEDS_WATCHDOG_NAME",panel
        if key=="watchdog" and line.lstrip().startswith(_WD_TOKEN_PROMPT):
            if line != _WD_TOKEN_PROMPT or int(col) not in (len(line),len(line)+1):
                return "CHECK_CONSOLE",panel
            if unattended:
                # The hint may wrap on a narrow terminal. Only accept the two
                # latest visible non-blank lines, never an old scrollback hit.
                view=read("capture-pane","-p","-J","-t",panel,"-S","0","-E",row)
                rows=[item.rstrip() for item in view.splitlines() if item.strip()]
                if rows[-2:] != [_WD_TOKEN_HINT,_WD_TOKEN_PROMPT]:
                    return "CHECK_CONSOLE",panel
            return "NEEDS_WATCHDOG_TOKEN",panel
        if (key=="monitor" and not line and int(col)==0
                and not os.path.lexists(HOME/".config/bot-client/data/default.profile")):
            history=read("capture-pane","-p","-J","-t",panel,"-S","-32","-E",row)
            if _obscured_token(history,rec["pid"]):
                return "BOT_PROMPT_OBSCURED",panel
        if key=="monitor" and line.endswith(":") and int(col) not in (len(line),len(line)+1):return "CHECK_CONSOLE",None
        if key=="monitor" and line=="Input BotToken:":return "NEEDS_BOT_TOKEN",panel
        if key=="monitor" and re.fullmatch(r"(?:Input |Enter )?(?:Telegram )?Chat[ _-]?ID:",line,re.I):
            return "NEEDS_CHAT_ID",panel
        if line.endswith((':','?')) and len(line)<120:return "CHECK_CONSOLE",panel
        return "NO_PROMPT_SEEN",panel
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError):
        return "UNKNOWN",None


def heartbeat_age(pid,rec):
    """Read only matching heartbeat rows for this process. No connectivity claims."""
    try:
        born=int(time.time()-time.clock_gettime(time.CLOCK_BOOTTIME)+rec['start']/os.sysconf('SC_CLK_TCK'))
        folder=health.context(pid)[1]
        if folder.resolve()!=folder:return None
        files=sorted(((p.lstat().st_mtime,p) for p in folder.glob('*.log')
                      if stat.S_ISREG(p.lstat().st_mode)),reverse=True)[:4]
        now=int(time.time())
        latest=0
        for _,p in files:
            with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
                st=os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode):continue
                f.seek(max(0,st.st_size-2097152))
                for line in reversed(f.read(2097152).splitlines()):
                    if b'.MonitorLoop|' not in line:continue
                    a=line.split(b'|',7)
                    if len(a)>=7 and a[3]==str(pid).encode() and health.HEART.fullmatch(a[5]) and re.fullmatch(rb'\d{10,20}',a[1]):
                        t=int(a[1][:10])
                        if born<=t<=now+1:latest=max(latest,t);break
            if latest and now-latest<95:break
        return max(0,now-latest) if latest else None
    except (OSError,ValueError,RuntimeError,KeyError,IndexError):
        return None


def stage(guard,rec):
    code,_=console_line(guard,rec)
    if code.startswith('NEEDS_') or code in ('CHECK_CONSOLE','BOT_PROMPT_OBSCURED'):return code
    if code=='UNKNOWN':return 'CHECK_CONSOLE'
    if guard.role=='monitor':
        return 'PROFILE_PRESENT_VERIFY_BOT' if _bot_profile_exists() else 'NO_BOT_PROFILE_CHECK_CONSOLE'
    age=heartbeat_age(rec['pid'],rec)
    if age is None:return 'NO_HB_SEEN_CHECK_CONSOLE'
    return ('HB=' if age<95 else 'STALE_HB=')+str(age)+'s'


def submit_watchdog_name(guard,rec,name):
    """Only during explicit setup. No sending in the bot pane or into an attached session."""
    if guard.key!='watchdog' or guard.role!='watchdog' or not re.fullmatch('[a-zA-Z0-9_-]{1,64}',name):
        return False
    if rec.get('boot')!=BOOT or rec.get('role')!='watchdog':return False
    for attempt in (0,1):
        if attempt:time.sleep(.2)
        with lock():
            if read_state('watchdog').get('running')!=rec or not guard.matches(rec):return False
            if guard.relevant_pids()!=[rec['pid']] or guard.exe!=HOME/'moontrader/MTCore':return False
            if command_line(rec['pid'])[1:]!=['--watchdog-mode','--no-update']:return False
            code,panel=console_line(guard,rec,unattended=True)
            if code!='NEEDS_WATCHDOG_NAME' or not panel:return False
            if not attempt:
                binding=panel
                continue
            if binding!=panel:return False
            keys=["%02x"%b for b in name.encode("ascii")]
            tmux("send-keys","-t",panel,"-H",*keys,"0d",key="watchdog")
            return True
    return False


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
        self.core_hold = None
        self.observed_exit = None
        self.setup_next = 0
        self.setup_code = ""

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
                        if self.key:
                            state.pop('hold',None)
                            state.pop('setup_notice',None)
                            if not auto:
                                state['attempt_boot']=BOOT
                                state['restarts']=[]
                            if auto and self.role=='watchdog':state['verify_start']=pid
                            else:state.pop('verify_start',None)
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

    def recover_core(self, state, rec):
        # Called under the same lock as --stop. Keep the last managed identity
        # through launch failures, rate limiting, service restarts and reboots.
        # Neither an empty state nor the presence of a profile arms a core.
        reboot = BOOT != rec["boot"]
        cause = "REBOOT" if reboot else ("CRASH_MARKER" if marker(rec) else "UNMARKED_EXIT")
        previous = f"{cause} old_pid={rec['pid']}"

        def hold(reason):
            key = (rec["boot"], rec["pid"], rec["start"], reason)
            if self.core_hold == key:
                return []
            self.core_hold = key
            return [f"WARN {previous} / {reason}"]

        if self.alive(rec) or pane(self.key) or self.relevant_pids():
            return hold("process or session conflict, recovery blocked")
        # A missing marker does not tell us how or why the process exited.
        # Keep the existing diagnostic snippet's journal pattern recognizable.
        identity = (rec["boot"], rec["pid"], rec["start"])
        if cause == "UNMARKED_EXIT" and self.observed_exit != identity:
            self.observed_exit = identity
            print(f"WARN process ended without crash marker. {previous} / MTCore", flush=True)
        if not any(a == "--profile" or a.startswith("--profile=") for a in self.args):
            profile = Path(self.settings.get("MT_DEFAULT_PROFILE_CONFIG", ""))
            if not profile.is_file() or profile.stat().st_size == 0:
                return hold("no saved default profile. Manual start required to finish setup.")
        now = time.time()
        history = allowed(state.get("restarts", []), now)
        if len(history) >= 3:
            return hold("restart limit 3/600s, waiting for a free attempt")
        self.core_hold = None
        state["restarts"] = history + [now]
        save(state, self.key)  # Charge even an interrupted or failed attempt.
        attempt = f"{len(history) + 1}/3"
        print(f"INFO RECOVERY {previous} attempt={attempt}", flush=True)
        try:
            self.start(state, auto=True, no_update=True)
        except (RuntimeError, subprocess.SubprocessError, OSError, KeyError) as err:
            return [f"WARN {previous} / automatic start failed {attempt} ({type(err).__name__})"]
        pid = state["running"]["pid"]
        label = "START after reboot" if reboot else "RESTART"
        return [f"{label} / {previous} / attempt={attempt} PID={pid}"]

    def recover_duo(self,state,rec):
        """Under the controller lock. A hold never clears intent. A stop always disarms."""
        if (self.role not in PAIR or self.key!=self.role or rec.get('role')!=self.role
                or type(rec.get('pid')) is not int or rec['pid']<=1
                or type(rec.get('start')) is not int or rec['start']<=0
                or not isinstance(rec.get('boot'),str) or not rec['boot']
                or not isinstance(rec.get('since'),(float,int)) or rec.get('stopping')):
            raise RuntimeError("Bad Duo record")
        def hold(reason):
            key=[rec['boot'],rec['pid'],rec['start'],reason]
            if state.get('hold')==key:return []
            state['hold']=key
            save(state,self.key)
            return ['WARN '+reason]
        if self.alive(rec) or self.relevant_pids() or pane(self.key):
            return hold('process or session conflict. Automatic start blocked.')
        if self.role=='watchdog' and self.args!=['--watchdog-mode','--no-update']:
            return hold('Unexpected Watchdog mode. Automatic start blocked.')
        reboot=rec['boot']!=BOOT
        now=time.time()
        charged=state.get('attempt_boot')
        prior=state.get('restarts',[])
        if charged!=BOOT and (reboot or charged is not None):prior=[]
        history=allowed(prior,now)
        if len(history)>=3:
            return hold('restart limit 3/600s, process down. Retry pending.')
        cause='reboot' if reboot else ('crash marker' if marker(rec) else 'unexpected exit')
        state.pop('hold',None)
        state['attempt_boot']=BOOT
        state['restarts']=history+[now]
        save(state,self.key)
        try:
            self.start(state,auto=True)
        except (RuntimeError,subprocess.SubprocessError,OSError,KeyError) as err:
            return ['WARN launch failed, retry pending. '+type(err).__name__]
        return [f"RESTART after {cause}. Attempt {len(history)+1}/3, PID {state['running']['pid']}. Verify connections."]

    def step(self):
        state = read_state(self.key)
        rec = state.get("running")
        if not rec:
            self._notice_empty = True
            self.core_hold = None
            return []
        if self.role == "core" and not (
            rec.get("role") == "core" and type(rec.get("pid")) is int and rec["pid"] > 1
            and type(rec.get("start")) is int and rec["start"] > 0
            and isinstance(rec.get("boot"), str) and rec["boot"]
            and isinstance(rec.get("since"), (float, int))
        ):
            if self.core_hold == "invalid":
                return []
            self.core_hold = "invalid"
            return ["WARN invalid managed core record. Manual start required."]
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
            if self.key and time.monotonic()>=self.setup_next:
                self.setup_next=time.monotonic()+15
                code,_=console_line(self,rec)
                self.setup_code=code
                if classify(self.role,"WARN "+code)=="setup":
                    key=[rec['boot'],rec['pid'],code]
                    self._notice_confirmed_prompt = code if state.get('setup_notice')==key else None
                    if state.get('setup_notice')!=key and time.time()-rec['since']>=45:
                        state['setup_notice']=key
                        save(state,self.key)
                        return ['WARN '+code+' / MoonTrader '+self.key+' --attach']
                    return []
                if state.get('setup_notice') and code=='NO_PROMPT_SEEN':
                    state.pop('setup_notice',None)
                    save(state,self.key)
            self._notice_prompt = bool(state.get("setup_notice") or
                                       self.setup_code not in ("", "NO_PROMPT_SEEN", "UNKNOWN"))
            if self.role == "monitor":
                stopped = health.identity(rec["pid"])[1] in ("T", "t")
                self._notice_live = (rec, None, stopped)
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
                self._notice_live = (rec, self.health, status in ("T", "t"))
                notes=self.health.sample(time.monotonic(),status,self.reader)
                if self.key=='watchdog' and 'INFO FIRST_HEARTBEAT' in notes and state.get('verify_start')==pid:
                    state.pop('verify_start',None)
                    save(state,self.key)
                    notes.append('CLEAR Watchdog heartbeat observed. Check monitored cores.')
                return notes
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
        if self.role == "core":
            return self.recover_core(state, rec)
        if self.key:
            return self.recover_duo(state, rec)
        if pane(self.key):
            # Extra panes opened by the operator survive the application. Free the name, kill nothing.
            name = f"{session_name(self.key)}-old-{int(time.time())}"
            tmux("rename-session", "-t", "=" + session_name(self.key), name, key=self.key)
        state.pop("running")
        save(state, self.key)  # no repeated launch on ambiguous exit or failed start
        reboot = BOOT != rec["boot"]
        crashed = not reboot and marker(rec)
        # Standalone Watchdog or BotClient retains the single-role policy.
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
                stage(self,rec) if self.key and not conflict and not rec.get('stopping') else "",
            )
        elif pane(self.key) or self.relevant_pids():
            print(ROLES[self.role], "unmanaged or conflict")
        else:
            print(ROLES[self.role], "stopped" if not rec else "not running, pending check")


def watch_cycle(guards, failed, notices):
    batch = []
    for guard in guards:
        guard._notice_live = None
        guard._notice_empty = False
        guard._notice_prompt = False
        guard._notice_confirmed_prompt = None
        try:
            with lock():
                events = guard.step()
            if guard.role in failed:
                failed.remove(guard.role)
                events.insert(0, "CLEAR Guardian check")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
            guard._notice_live = None
            guard._notice_empty = False
            guard._notice_confirmed_prompt = None
            events = [] if guard.role in failed else ["WARN Guardian check failed"]
            failed.add(guard.role)
        for event in events:
            print(event + " / " + ROLES[guard.role], flush=True)
        batch.append((guard, events))
    # No lock on app state, no network in this thread. Never restart an app for an alert error.
    if notices is not None:
        try:
            notices.update(batch, time.monotonic())
            notices.fault = False
        except Exception as exc:
            if not getattr(notices, "fault", False):
                print("Guardian notification check failed", type(exc).__name__, flush=True)
            notices.fault = True


def watch(guards):
    failed = set()
    for guard in guards:
        print("INFO Guardian active / " + ROLES[guard.role], flush=True)
    try:
        notices = Notices(guards[0].settings)
        if notices.chats:
            failed.update(role for role, state in notices.engine.data["roles"].items()
                          if "check_failed" in state["open"])
    except Exception as exc:
        notices = None
        print("Guardian notifications unavailable", type(exc).__name__, flush=True)
    while True:
        watch_cycle(guards, failed, notices)
        if notices is not None and notices.busy:
            notices.sleep_and_ack(3)
        else:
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
        # Pin the loaded release so the local updater can verify its inode
        # through /proc, including after an interrupted deployment.
        with open(__file__, "rb"):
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
        if guard.key:
            rec=state['running']
            ensure(not rec.get('stopping') and guard.relevant_pids()==[rec['pid']] and
                   len(panes(guard.key))==1 and
                   (guard.key!='watchdog' or '--watchdog-mode' in command_line(rec['pid'])),
                   'Unsafe console selection. Check MoonTrader --status.')
    if sys.stdin.isatty():
        os.execv(
            TMUX[0], server(guard.key) + ["attach-session", "-t", "=" + session_name(guard.key)]
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as e:
        sys.exit(str(e) if isinstance(e, RuntimeError) else "Guardian error: " + type(e).__name__)
