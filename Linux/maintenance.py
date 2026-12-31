#!/usr/bin/python3 -I
"""In-place migration of known installations. Never start, stop or attach to a trading application."""
import contextlib
import fcntl
import hashlib
import json
import os
import pwd
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
LIB = Path("/usr/local/lib/moontrader")
UNITS = Path("/etc/systemd/system")
META = Path("/etc/moontrader/install.json")
LAUNCHER = Path("/usr/local/bin/MoonTrader")
INSTALL_LOCK = Path("/run/moontrader-install.lock")
PROC = Path("/proc")
GUARD = "mtguardian.service"
SESSIONS = {"core": "moontrader-session.service",
            "watchdog": "moontrader-session-watchdog.service",
            "monitor": "moontrader-session-monitor.service"}
ARGS = {"core": ([], [b"--no-update"]), "watchdog": ([b"--watchdog-mode", b"--no-update"],),
        "monitor": ([],)}
CODE = ("firstboot.py", "guardian.py")
# SHA-256 of existing units with only the exact User= assignment normalized.
TEMPLATE = {
    "core": "9b99049b7fc57275aa286ff2c70381e43ef331739bcd95671a20cf9472fa9b5a",
    "watchdog": "d450a2b4682093b8e230cf9331e194b5c7d4a5dc08f274824e6ef76ddadb0528",
    "monitor": "368a2db107aa7162150e2c5792ecdbe18d174227a0a5b5733d9601a2943d4174",
    "guard-core": "eb290dad8231419038c3e8c1c0254d3986807f003a17e1ca8c84102e35ec0f4d",
    "guard-duo": "b84ceb4a4e7056082452a6fc29baffac0f2e3cbaaa24fc567cd45b01b5c0f583",
}
# Exact (guardian.py, firstboot.py) pairs. None means the helper is absent, never unreadable.
CORE_OLD = "974061257d22c7cb75a4e6fe0d3cac376bfc996928b9896fa518258cb90e2f72"
CORE_BOOT = "28b77bddb0ef614e485d9fbee82d1a7c2ed9391ad3369dce48703247bcd3d11d"
DUO_V1 = "3f4525c047fad959cf7e553bc0a641ce93f08f52f0bc4bba51a4658885cdf8c0"
# Pilot 4ce762c shipped the same two files for both roles. layout() still
# authenticates role-specific unit templates and install metadata.
PILOT_05 = ("1f6acf228bc03749d8d8b5bb2e4e25855cf6e9d906201842918df69077e2523b",
            "15a757356c853b1437e3695d324dc9adbf964053d132481c33ab6883689410b9")
KNOWN = {
    "core": {PILOT_05, (CORE_OLD, None), (CORE_OLD, CORE_BOOT),
             ("6f62b3e931c263681ae81c12f6145b94b91cd20cdecbfb47298a1e2cbac025c5", CORE_BOOT)},
    "duo": {
        PILOT_05,
        (DUO_V1, "c7102c3036457f9ef33860e9834392ee6f2eb6dd3198ffd4aa4e51135cfac318"),
        ("911720d69e1bff19148a6d4ac7fd4b3215eb273ccfb91f0683904e14fe8edaf9",
         "e5f07361fc629b05ef80a031fa693ebe1acf007c7c730d1258e57e5a27e0be20"),
        ("be1b1869a7110627e3775459230fa86984d63fb00cab08fca56c97696ec72817",
         "15a757356c853b1437e3695d324dc9adbf964053d132481c33ab6883689410b9"),
    },
}


class Blocked(RuntimeError):
    pass


def check(ok, reason):
    if not ok:
        raise Blocked(reason)


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def read(path, uid=0):
    st = path.lstat()
    check(path.resolve() == path and stat.S_ISREG(st.st_mode) and not st.st_mode & 0o022
          and st.st_uid == uid and st.st_nlink == 1 and st.st_size < 262144, "Check " + path.name)
    if uid == 0:
        for directory in path.parents:
            parent = directory.lstat()
            check(parent.st_uid == 0 and not parent.st_mode & 0o022, "Check parent of " + path.name)
    return path.read_bytes()


def installed(name):
    path = LIB / name
    if name == "firstboot.py" and not os.path.lexists(path):
        return None
    return read(path)


def compatible(mode, old, new):
    key = digest(old["guardian.py"]), digest(old["firstboot.py"])
    check(old == new or key in KNOWN[mode], "Unknown controller or helper. No overwrite.")


def roles(mode):
    return ("core",) if mode == "core" else ("watchdog", "monitor")


def control(*args):
    check(args[0] == "show" or args == ("restart", GUARD), "Unexpected service operation")
    job = subprocess.run(["/usr/bin/systemctl", "--no-pager", *args], stdin=subprocess.DEVNULL,
                         capture_output=True, timeout=60, text=True)
    if (args[0] == "show" and args[1] == "moontrader-firstboot.service" and
            job.returncode == 4 and job.stdout.strip() == "inactive" and
            not os.path.lexists(UNITS / args[1])):
        return "inactive"
    check(job.returncode == 0, "Check systemctl " + args[0] + " " + args[1])
    return job.stdout.strip()


def layout(mode):
    meta = json.loads(read(META))
    check(meta.get("role") == mode and meta.get("guardian") is True
          and re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9.-]*", meta["user"]), "Unexpected owner or role")
    owner = pwd.getpwnam(meta["user"])
    home = Path(owner.pw_dir)
    data = home / "MTGuardian"
    for directory in (home, data):
        st = directory.lstat()
        check(directory.resolve() == directory and stat.S_ISDIR(st.st_mode) and st.st_uid == owner.pw_uid
              and not st.st_mode & 0o022, "Check home or Guardian directory")
    first = "moontrader-duo-firstboot.service" if mode == "duo" else "moontrader-firstboot.service"
    check(not os.path.lexists(data / ".pending-first-boot") and
          control("show", first, "-p", "ActiveState", "--value") in ("inactive", "failed"),
          "First boot pending or active")
    check(digest(read(LAUNCHER)) == "8120616d20c7de9def3a7d291a9d72d61aa45947194987fd25a26243e194c7cb",
          "Custom launcher")
    check(read(LIB / "mt_health.py") == (BASE / "mt_health.py").read_bytes(), "Custom health monitor")
    templates = {role: SESSIONS[role] for role in roles(mode)}
    templates["guard-" + mode] = GUARD
    for key, unit in templates.items():
        body = read(UNITS / unit)
        line = b"\nUser=" + owner.pw_name.encode() + b"\n"
        check(body.count(line) == 1 and digest(body.replace(line, b"\nUser=@OWNER@\n")) == TEMPLATE[key],
              "Custom unit " + unit)
    return owner


def service(unit, owner):
    props = ("User,MainPID,ActiveState,SubState,UnitFileState,ControlGroup,FragmentPath,DropInPaths,"
             "KillMode,NeedDaemonReload,ConsistsOf,RequiredBy,BoundBy,PropagatesStopTo,ExecStop,"
             "ExecStopPost,InvocationID,Job")
    values = control("show", unit, "-p", props)
    d = dict(line.split("=", 1) for line in values.splitlines() if "=" in line)
    pid = int(d["MainPID"])
    check(pid > 1 and d.get("ActiveState") == "active" and d.get("SubState") == "running"
          and d.get("UnitFileState") == "enabled" and d.get("User") == owner.pw_name
          and d.get("FragmentPath") == str(UNITS / unit) and d.get("ControlGroup") == "/system.slice/" + unit
          and d.get("KillMode") == "control-group" and d.get("NeedDaemonReload") == "no"
          and not d.get("DropInPaths") and d.get("InvocationID") and d.get("Job", "") in ("", "0"),
          "Check active unit " + unit)
    if unit == GUARD:
        check(not any(d.get(k) for k in ("BoundBy", "ConsistsOf", "RequiredBy", "PropagatesStopTo",
                                         "ExecStop", "ExecStopPost")), "Custom Guardian dependencies")
        args = (PROC / str(pid) / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        check(args == [b"/usr/bin/python3", b"-I", b"-u", os.fsencode(LIB / "guardian.py"), b"--watch"],
              "Guardian command")
    return pid, d["InvocationID"]


def pinned(pid):
    for fd in (PROC / str(pid) / "fd").iterdir():
        try:
            if fd.samefile(LIB / "guardian.py"):
                return True
        except FileNotFoundError:
            pass
    return False


def udp(proc):
    sockets = set()
    for fd in (proc / "fd").iterdir():
        try:
            target = re.fullmatch(r"socket:\[(\d+)\]", os.readlink(fd))
            if target:
                sockets.add(target[1])
        except FileNotFoundError:
            pass
    for table in ("udp", "udp6"):
        path = proc / "net" / table
        if path.exists():
            with path.open() as stream:
                for line in stream:
                    row = line.split()
                    if len(row) > 9 and row[1].endswith(":1092") and row[2].endswith(":0000") and row[9] in sockets:
                        return True
    return False


def snapshot(mode, owner):
    """Match the recorded process, executable, role, start ticks and the independent tmux unit."""
    check(layout(mode) == owner, "Installation changed")
    servers = {role: service(SESSIONS[role], owner) for role in roles(mode)}
    home = Path(owner.pw_dir)
    data = home / "MTGuardian"
    old = data / ".guardian-alerts.json"
    if os.path.lexists(old):
        check(json.loads(read(old, owner.pw_uid)) == [], "Previous Telegram queue still pending")
    boot = (PROC / "sys/kernel/random/boot_id").read_text().strip()
    found = {}
    health = ""
    for proc in PROC.glob("[0-9]*"):
        try:
            name = (proc / "comm").read_bytes().strip()
            if name not in (b"MTCore", b"BotClient"):
                continue
            fields = (proc / "stat").read_bytes().rsplit(b") ", 1)[1].split()
            if fields[0] in (b"X", b"Z"):
                continue
        except (FileNotFoundError, ProcessLookupError):
            continue
        role = "monitor" if name == b"BotClient" else ("watchdog" if mode == "duo" else "core")
        check(role in servers and role not in found and fields[0] not in (b"T", b"t", b"D"), "Application conflict")
        group = (proc / "cgroup").read_text().splitlines()
        exe = home / "moontrader" / ("BotClient/BotClient" if role == "monitor" else "MTCore")
        args = (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")[1:]
        check(args in ARGS[role] and proc.stat().st_uid == owner.pw_uid and exe.resolve() == exe
              and (proc / "exe").samefile(exe) and "0::/system.slice/" + SESSIONS[role] in group,
              "Check application mode or cgroup")
        suffix = "" if role == "core" else "-" + role
        record = json.loads(read(data / (".guardian-state" + suffix + ".json"), owner.pw_uid))["running"]
        pid, ticks = int(proc.name), int(fields[19])
        check(record.get("pid") == pid and record.get("start") == ticks and record.get("boot") == boot
              and record.get("role") == role and not record.get("stopping") and not record.get("adopted")
              and record.get("server") == str(servers[role][0]), "Application record or session changed")
        if role == "core":
            import guardian
            age = guardian.heartbeat_age(pid, record)
            check(age is not None and 0 <= age < 95 and udp(proc), "Check core heartbeat or UDP 4242")
            health = " HB=" + str(age) + "s UDP=4242"
        found[role] = (pid, ticks)
    check(set(found) == set(servers), "Expected managed processes. Check MoonTrader --status.")
    return (servers, found), health


def store(path, body):
    with path.open("xb") as file:
        file.write(body)
        file.flush()
        os.fchmod(file.fileno(), 0o644)
        os.fsync(file.fileno())
    check(path.read_bytes() == body, "Staging failed")


def sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def finish(owner, new, action="finish"):
    check(action in ("prepare", "finish"), "Invalid profile operation")
    check(sys.stdin.isatty() and sys.stdout.isatty(), "Direct SSH terminal required")
    # Use the installed helper when possible so that the observer can identify
    # the interactive wizard by its exact command line. Older builds need a
    # temporary copy without replacing the installed controller.
    with contextlib.ExitStack() as cleanup:
        work = LIB
        if any(installed(n) != body for n, body in new.items()):
            work = Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix="mt-finish.", dir="/tmp")))
            for key, body in {**new, "mt_health.py": read(LIB / "mt_health.py")}.items():
                store(work / key, body)
            os.chown(work, 0, owner.pw_gid)
            os.chmod(work, 0o750)
        env = dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME=owner.pw_dir, LANG="C.UTF-8",
                   LC_ALL="C.UTF-8", USER=owner.pw_name, LOGNAME=owner.pw_name,
                   TERM=os.environ.get("TERM", "xterm-256color"))
        args = ["/usr/bin/python3", "-IB", "-u", str(work / "firstboot.py"), "--" + action]
        if owner.pw_uid:
            args = ["/usr/sbin/runuser", "-u", owner.pw_name, "--", *args]
        return subprocess.run(args, cwd="/", env=env).returncode


@contextlib.contextmanager
def locked(path, uid, *, directory=False, create=False):
    flags = os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK
    flags |= os.O_DIRECTORY if directory else 0
    flags |= os.O_CREAT if create else 0
    fd = os.open(path, flags, 0o600)
    try:
        st = os.fstat(fd)
        check(st.st_uid == uid and not st.st_mode & 0o022 and
              (directory or (stat.S_ISREG(st.st_mode) and st.st_nlink == 1)), "Unexpected lock")
        end = time.monotonic() + 8
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                check(time.monotonic() < end, "Another application operation is busy")
                time.sleep(0.2)
        yield
    finally:
        os.close(fd)


def restart(owner, expect_pin):
    control("restart", GUARD)
    until = time.monotonic() + 10
    while time.monotonic() < until:
        current = service(GUARD, owner)
        if not expect_pin or pinned(current[0]):
            time.sleep(1)
            check(service(GUARD, owner) == current, "Guardian did not stay active")
            return current
        time.sleep(0.2)
    raise Blocked("New Guardian did not load")


def migrate(mode, owner, old, new, previous, identity):
    # The application's lock is held from the identity check until restart verification.
    # Preserve the old inodes as well as independent files for recovery after a failed swap.
    backup = Path(tempfile.mkdtemp(prefix="backup.guardian.", dir=LIB))
    for name in CODE:
        if old[name] is not None:
            store(backup / name, old[name])
        else:
            store(backup / (name + ".absent"), b"")
        store(backup / (name + ".new"), new[name])
    sync(backup)
    sync(LIB)
    print("[BACKUP]", backup, flush=True)
    changed = []
    attempted = False
    old_pin = digest(old["guardian.py"]) != DUO_V1
    signals = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
    saved = {sig: signal.signal(sig, signal.SIG_IGN) for sig in signals}
    try:
        check(snapshot(mode, owner)[0] == identity and service(GUARD, owner) == previous,
              "Changes before update")
        for name in CODE:
            check(installed(name) == old[name], "Concurrent code changes")
            if old[name] == new[name]:
                continue
            path = LIB / name
            original = backup / (name + ".original")
            if old[name] is not None:
                os.link(path, original, follow_symlinks=False)
                try:
                    os.replace(backup / (name + ".new"), path)
                except BaseException:
                    original.unlink()
                    raise
            else:
                # Refuse to overwrite a file created concurrently.
                os.link(backup / (name + ".new"), path, follow_symlinks=False)
                (backup / (name + ".new")).unlink()
            changed.append(name)
        sync(LIB)
        check(all(installed(n) == new[n] for n in CODE) and service(GUARD, owner) == previous
              and snapshot(mode, owner)[0] == identity, "Changes before restart")
        if "guardian.py" in changed:
            attempted = True
            current = restart(owner, True)
            check(current != previous, "Previous Guardian still loaded")
        else:
            current = previous
        check(snapshot(mode, owner)[0] == identity and service(GUARD, owner) == current
              and pinned(current[0]), "Check live process identities")
    except BaseException:
        for name in reversed(changed):
            check(installed(name) == new[name], "Concurrent code change. Check backup.")
            if old[name] is None:
                (LIB / name).unlink()
            else:
                os.replace(backup / (name + ".original"), LIB / name)
        sync(LIB)
        if attempted:
            restart(owner, old_pin)
        check(snapshot(mode, owner)[0] == identity, "Check rollback and application processes")
        print("[ROLLBACK] No update applied. Check MoonTrader --status.")
        raise
    finally:
        for sig, prior in saved.items():
            signal.signal(sig, prior)


def observer(data, owner, mode, identity):
    """Report only aggregate counts for this boot and the exact application processes."""
    try:
        boot = (PROC / "sys/kernel/random/boot_id").read_text().strip()
        path = data / ".guardian-notices-v1.json"
        state = json.loads(read(path, owner.pw_uid))
        check(state["version"] == 1 and state["boot"] == boot and state["boxes"], "No current notice state")
        opened = 0
        for role in roles(mode):
            item = state["roles"][role]
            check(item["identity"] == [boot, *identity[1][role]], "Guardian is watching another instance")
            opened += len(item["open"])
        hb = state["roles"]["core" if mode == "core" else "watchdog"]
        count = int(hb["count"])
        age = time.monotonic() - hb["last"]
        pending = sum(len(box) for box in state["boxes"].values())
        status = "OK" if count >= 2 and 0 <= age < 95 and not (opened or pending or state["wait"]) else "SEND"
        print(f"[{status}] observed={count}HB age={int(age)}s open={opened} pending={pending}")
    except (OSError, Blocked, ValueError, TypeError, KeyError, OverflowError):
        print("[SEND] No verified observer sample yet. Check after three minutes.")


def main(mode, action):
    check(mode in KNOWN and (action in ("check", "upgrade") or
                             (mode == "duo" and action in ("prepare", "finish"))), "Invalid operation")
    check(os.geteuid() == 0, "Root required")
    os.umask(0o077)
    new = {name: (BASE / name).read_bytes() for name in CODE}
    for name in CODE:
        compile(new[name], name, "exec")
    with contextlib.ExitStack() as locks:
        if action != "check" or os.path.lexists(INSTALL_LOCK):
            locks.enter_context(locked(INSTALL_LOCK, 0, create=action != "check"))
        owner = layout(mode)
        old = {name: installed(name) for name in CODE}
        compatible(mode, old, new)
        if action in ("prepare", "finish"):
            return finish(owner, new, action)
        data = Path(owner.pw_dir) / "MTGuardian"
        locks.enter_context(locked(data, owner.pw_uid, directory=True))
        locks.enter_context(locked(data / ".guardian.lock", owner.pw_uid))
        previous = service(GUARD, owner)
        check(digest(old["guardian.py"]) == DUO_V1 or pinned(previous[0]), "Check loaded Guardian")
        identity, hb = snapshot(mode, owner)
        detail = mode + " PID=" + ",".join(str(pid) for pid, _ in identity[1].values()) + hb
        if old == new:
            print("[PRESENT]", detail, "Current Guardian already loaded.")
            if action == "check":
                observer(data, owner, mode, identity)
        elif action == "check":
            print("[READY]", detail, "firstboot=" + ("present" if old["firstboot.py"] else "missing"))
        else:
            migrate(mode, owner, old, new, previous, identity)
            print("[UPDATED]", detail, "Application PIDs unchanged.")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(BASE))
    try:
        check(len(sys.argv) == 3, "Specify core|duo and check|prepare|upgrade|finish")
        sys.exit(main(*sys.argv[1:]))
    except Exception as error:
        sys.exit("[SEND] " + (str(error) if isinstance(error, Blocked) else type(error).__name__))
