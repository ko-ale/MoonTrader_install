#!/usr/bin/python3 -I
"""One-time setup after the installation reboot, for a core or a monitor pair."""
import contextlib
import fcntl
import getpass
import json
import stat
import warnings
import os
import pwd
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guardian as g

PENDING = g.DATA / ".pending-first-boot"
LAUNCHER = "/usr/local/bin/MoonTrader"
SERVICES = ("moontrader-session", "mtguardian")
PROMPT = "Profile name:"
FORMAT = "#{pid} #{session_name} #{pane_id} #{pane_pid} #{session_attached} #{pane_in_mode} #{cursor_x} #{cursor_y}"


def run(*args, timeout=15):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=timeout, text=True, errors="replace")
    g.ensure(result.returncode == 0, Path(args[0]).name + " failed")
    return result.stdout.strip()


def claim():
    # The boot ID is recorded only after the new installation passed its checks.
    with g.lock():
        if not PENDING.exists():
            return False
        previous = PENDING.read_text().strip()
        if previous == g.BOOT:
            return False
        PENDING.unlink()  # Even a failed attempt must not type at the next boot.
        g.ensure(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", previous),
                 "Invalid installation boot ID")
        return True


def ready():
    deadline = time.monotonic() + 40
    while True:
        try:
            states = run("/usr/bin/systemctl", "is-active", *SERVICES).splitlines()
            if states == ["active", "active"] and g.server_pid():
                print("moontrader-session: active\nmtguardian: active")
                return
        except RuntimeError:
            pass
        g.ensure(time.monotonic() < deadline, "Both services and the tmux base session must be ready")
        time.sleep(1)


def verified_pane(guard, record):
    current = g.read_state().get("running")
    g.ensure(current == record and not record.get("adopted") and not record.get("stopping")
             and record.get("boot") == g.BOOT and guard.matches(record)
             and guard.relevant_pids() == [record["pid"]]
             and g.server_pid() == record["server"], "MTCore process changed")
    panes = g.panes()
    g.ensure(len(panes) == 1 and panes[0][1] == str(record["pid"]), "Ambiguous MTCore pane")
    return panes[0][0]


def at_prompt(record, pane):
    # Read the cursor line only. A copy of the prompt in the scrollback is irrelevant.
    info = g.tmux("display-message", "-p", "-t", pane, FORMAT).stdout.split()
    expected = [str(record["server"]), "mt", pane, str(record["pid"]), "0", "0"]
    g.ensure(len(info) == 8 and info[:6] == expected, "Pane changed or an operator connected")
    col, row = info[-2:]
    if not row.isdigit() or col not in (str(len(PROMPT)), str(len(PROMPT) + 1)):
        return False
    line = g.tmux("capture-pane", "-p", "-t", pane, "-S", row, "-E", row).stdout
    return line.rstrip(" \r\n") == PROMPT


def fill(guard, name, timeout=120):
    deadline = time.monotonic() + timeout
    with g.lock():
        record = g.read_state().get("running")
        g.ensure(record, "No supervised MTCore session")
        pane = verified_pane(guard, record)
    while time.monotonic() < deadline:
        if at_prompt(record, pane):
            time.sleep(0.15)
            with g.lock():
                g.ensure(verified_pane(guard, record) == pane, "MTCore pane changed")
                if at_prompt(record, pane):
                    # Pass ASCII bytes literally, including leading hyphens and names like 'enter'.
                    keys = ["%02x" % byte for byte in name.encode("ascii")]
                    g.tmux("send-keys", "-t", pane, "-H", *keys, "0d")
                    print("Profile name submitted once. Continue with MoonTrader --attach")
                    return
        time.sleep(0.4)
    raise RuntimeError("Profile prompt timeout. No input sent")


def start_member(role):
    with g.lock():
        guard = g.Guardian(role, "duo")
        # A previous launch, including an explicit stop, always takes precedence.
        g.ensure(not os.path.lexists(g.state_file(role)), "Prior launch detected")
        root = g.HOME / "moontrader"
        exe = root / ("MTCore" if role == "watchdog" else "BotClient/BotClient")
        expected = ["--watchdog-mode", "--no-update"] if role == "watchdog" else []
        g.ensure(guard.exe == exe and exe.resolve(strict=True) == exe and exe.is_file()
                 and os.access(exe, os.X_OK) and guard.args == expected,
                 "Unexpected program or arguments")
        # Use the same lock, PID checks and state as the CLI. No terminal input.
        state = {}
        guard.start(state, auto=True)
        rec = state["running"]
        g.ensure(guard.matches(rec) and guard.relevant_pids() == [rec["pid"]],
                 "First start not confirmed")
        print(g.ROLES[role], "managed PID", rec["pid"])
        return guard,rec


INPUT = g.DATA / ".duo-setup"
RECEIPT = g.DATA / ".duo-submission.json"
PROFILE = g.HOME / ".config/bot-client/data/default.profile"
TOKEN = "NEEDS_BOT_TOKEN"
CHAT = "NEEDS_CHAT_ID"
WD_NAME = "NEEDS_WATCHDOG_NAME"
WD_TOKEN = "NEEDS_WATCHDOG_TOKEN"
OBSCURED = "BOT_PROMPT_OBSCURED"
CLEAR = "NO_PROMPT_SEEN"


def owner_check():
    meta = json.loads(g.META.read_text())
    g.ensure(meta.get("user") == pwd.getpwuid(os.getuid()).pw_name
             and meta.get("role") == "duo" and meta.get("guardian") is True,
             "Unexpected installation owner or mode")
    g.ensure(not os.path.lexists(g.STATE), "Unexpected standalone state")
    g.ensure(g.DATA.resolve(strict=True) == g.DATA and g.HOME == Path(pwd.getpwuid(os.getuid()).pw_dir),
             "Unexpected owner directory")


@contextlib.contextmanager
def exclusive_wizard():
    # Separate from Guardian's short-lived controller lock. No lock during a user prompt
    # affects the running observer. A directory lock creates no permanent file.
    fd = os.open(g.DATA, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        g.ensure(st.st_uid == os.getuid() and not st.st_mode & 0o022, "Check MTGuardian directory")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Duo setup is already running") from None
        yield
    finally:
        os.close(fd)


def valid_chat(chat):
    return bool(re.fullmatch(r"[1-9][0-9]{0,18}", chat))


def valid_secret(token, chat):
    return bool(re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,128}", token) and valid_chat(chat))


def valid_watchdog(value):
    return bool(re.fullmatch(r"[A-Za-z0-9]{64}", value))


def display_watchdog(value):
    """Only the calling SSH terminal sees the newly generated value."""
    import termios
    import tty
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        print("\nWATCHDOG client token (save this now)\n" + value +
              "\nCopy the token, then press any key to continue.", file=sys.stderr, flush=True)
        g.ensure(os.read(fd, 1), "Token acknowledgement interrupted")
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, before)


def choose_watchdog():
    g.ensure(sys.stdin.isatty() and sys.stderr.isatty(), "Direct SSH terminal required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        while True:
            print("\nWATCHDOG client token\nGenerate new [G, Enter]\nUse existing [E]",
                  file=sys.stderr, flush=True)
            choice = getpass.getpass("Select [G/e] > ", stream=sys.stderr).lower()
            if choice in ("", "g"):
                value = secrets.token_hex(32)
                g.ensure(valid_watchdog(value), "Watchdog token generation failed")
                display_watchdog(value)
                return value
            if choice == "e":
                while True:
                    value = getpass.getpass("Existing WATCHDOG client token (hidden) > ", stream=sys.stderr)
                    if valid_watchdog(value):
                        return value
                    print("Use exactly 64 Latin letters or digits, without spaces.", file=sys.stderr)
            print("Choose G or E.", file=sys.stderr)


def watchdog_input_pipe():
    # install.sh captures only this pipe. Refuse an interactive stdout or a log file.
    g.ensure(stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode), "Expected installer pipe")
    sys.stdout.write(choose_watchdog() + "\n")


def watchdog_credentials():
    path = g.DATA / ".watchdog-setup"
    if not os.path.lexists(path):
        return None
    attrs, data = private_read(path)
    g.ensure(len(data) == 65 and data.endswith(b"\n"), "Check stored Watchdog input")
    token = data[:-1].decode("ascii")
    g.ensure(valid_watchdog(token), "Invalid stored Watchdog input")
    return attrs, token


def wd_record():
    return g.DATA / ".watchdog-submission.json"


def private_read(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        g.ensure(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1
                 and stat.S_IMODE(st.st_mode) == 0o600 and 0 < st.st_size < 1024,
                 "Check private setup file permissions")
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns), f.read(1024)


def credentials():
    if not os.path.lexists(INPUT):
        return None
    attrs, data = private_read(INPUT)
    fields = data.decode("ascii").splitlines()
    g.ensure(len(fields) == 2 and valid_secret(*fields), "Invalid stored BotClient input")
    return attrs, fields


def receipt():
    if not os.path.lexists(RECEIPT):
        return None
    value = json.loads(private_read(RECEIPT)[1])
    g.ensure(isinstance(value, dict) and value.get("stage") in ("token", "chat")
             and isinstance(value.get("binding"), list), "Check Duo submission record")
    return value


def binding(rec, panel, info):
    # No token, chat ID or token hash in the receipt. Changes to the file, pane, boot,
    # server, PID or process start time invalidate a previous token submission.
    return [rec["boot"], rec["server"], rec["pid"], rec["start"], panel,
            list(info[0]) if info else None]


def record_answer(rec, panel, info, stage):
    data = {"binding": binding(rec, panel, info), "stage": stage}
    g.write_private(RECEIPT, json.dumps(data) + "\n")
    g.ensure(receipt() == data, "Could not verify submission receipt")


def hidden(prompt):
    # Disallow getpass fallback to echoed input when a terminal is unavailable.
    g.ensure(sys.stdin.isatty() and sys.stdout.isatty(), "Use a direct SSH terminal")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt).strip()


def request_input():
    while True:
        token = hidden("BotClient control token (hidden, Enter skips BotClient): ")
        if not token:
            return None
        if valid_secret(token, "1"):
            break
        print("[BOT] Invalid control token format. Try again or press Enter to skip.")
    while True:
        chat = hidden("BotClient private Chat ID (positive, hidden, Enter skips BotClient): ")
        if not chat:
            return None
        if valid_secret(token, chat):
            break
        print("[BOT] Use a positive private Chat ID or press Enter to skip.")
    with g.lock():
        g.ensure(not os.path.lexists(INPUT) and not os.path.lexists(PROFILE),
                 "Existing profile or input kept")
        with INPUT.open("x", encoding="ascii") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(token + "\n" + chat + "\n")
            f.flush()
            os.fsync(f.fileno())
        info = credentials()
        g.ensure(info and info[1] == [token, chat], "Setup input changed")
        return info


def approved_chat(info):
    # Older/manual token submissions have no proof. Do not send an ID unattended.
    g.ensure(sys.stdin.isatty() and sys.stdout.isatty(), "Check BotClient manually")
    answer = input("Only if you entered the correct BotClient token for this session, type YES: ")
    g.ensure(answer.strip() == "YES", "Manual token not confirmed")
    chat = hidden("Confirm the private Chat ID (positive, hidden): ")
    g.ensure(valid_chat(chat) and (info is None or chat == info[1][1]), "Unconfirmed Chat ID")
    return chat


def verified(guard, rec):
    role = guard.role
    if role not in g.PAIR or guard.key != role or not rec or rec.get("role") != role:
        return False
    if rec.get("boot") != g.BOOT or rec.get("stopping") or rec.get("adopted"):
        return False
    expected = ["--watchdog-mode", "--no-update"] if role == "watchdog" else []
    exe = g.HOME / "moontrader" / ("MTCore" if role == "watchdog" else "BotClient/BotClient")
    if guard.args != expected or guard.exe != exe or exe.resolve(strict=True) != exe:
        return False
    if not exe.is_file() or not os.access(exe, os.X_OK):
        return False
    if g.read_state(role).get("running") != rec or not guard.matches(rec):
        return False
    pid = rec["pid"]
    if guard.relevant_pids() != [pid] or g.server_pid(role) != str(rec.get("server")):
        return False
    start, state = g.health.identity(pid)
    args = g.command_line(pid)
    return (start == rec["start"] and state not in ("T", "t", "Z", "X") and bool(args)
            and args[1:] == expected)


def inspect_one(role):
    a = g.Guardian(role, "duo")
    with g.lock():
        rec = g.read_state(role).get("running")
        g.ensure(verified(a, rec), "No matching managed process")
    return a, rec


def prepare_inputs():
    """Collect all missing secrets before the upgrade or the first pane write."""
    for role in g.PAIR:
        try:
            guard, rec = inspect_one(role)
            with g.lock():
                g.ensure(verified(guard, rec), "Process changed")
                code, panel = console(guard, rec)
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
            print("[CHECK]", role, "No verified console. Input skipped.")
            continue
        if not panel:
            print("[CHECK]", role, "Detach the console before configuring profiles.")
            continue
        if role == "watchdog" and code in (WD_NAME, WD_TOKEN):
            if os.path.lexists(wd_record()):
                print("[CHECK] Prior Watchdog submission. No repeat.")
                continue
            if watchdog_credentials() is not None:
                print("[WD] Keeping previously staged token.")
                continue
            token = choose_watchdog()
            with g.lock():
                g.ensure(verified(guard, rec) and console(guard, rec) == (code, panel)
                         and not os.path.lexists(wd_record()), "Watchdog changed during setup")
                with (g.DATA / ".watchdog-setup").open("x", encoding="ascii") as file:
                    os.fchmod(file.fileno(), 0o600)
                    file.write(token + "\n")
                    file.flush()
                    os.fsync(file.fileno())
                g.ensure(watchdog_credentials()[1] == token, "Failed to stage Watchdog token")
        if role == "monitor" and code in (TOKEN, OBSCURED) and not os.path.lexists(PROFILE):
            if code == OBSCURED:
                print("[BOT] Background logs displaced the prompt. No input will be sent to this pane.")
            if credentials() is None and not receipt():
                if request_input() is None:
                    print("[BOT] Skipped. Use Configure Profiles when the control token is available.")
            else:
                print("[BOT] Keeping previously staged setup data.")


def send_watchdog(guard, rec, panel, info):
    """Never use an empty answer. Recheck the live prompt and pane before pasting."""
    g.ensure(guard.role == guard.key == "watchdog" and info and valid_watchdog(info[1])
             and re.fullmatch(r"%[0-9]+", panel), "Check Watchdog input")
    def check_target():
        g.ensure(verified(guard, rec) and watchdog_credentials() == info
                 and not os.path.lexists(wd_record())
                 and g.console_line(guard, rec, unattended=True) == (WD_TOKEN, panel),
                 "Check Watchdog prompt or prior submission")
    with g.lock():
        check_target()
    time.sleep(0.20)
    with g.lock():
        check_target()
        key = "wd-" + secrets.token_hex(12)
        try:
            cp = subprocess.run(g.server("watchdog") + ["load-buffer", "-b", key, "-"],
                                input=info[1].encode("ascii") + b"\r", stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5)
            g.ensure(cp.returncode == 0, "Watchdog input preparation failed")
            check_target()
            # Record the attempt first so an interruption cannot replay a secret.
            with wd_record().open("x", encoding="ascii") as file:
                os.fchmod(file.fileno(), 0o600)
                file.write(json.dumps(binding(rec, panel, info)) + "\n")
                file.flush()
                os.fsync(file.fileno())
            g.ensure(verified(guard, rec) and watchdog_credentials() == info
                     and g.console_line(guard, rec, unattended=True) == (WD_TOKEN, panel),
                     "Watchdog prompt changed before input")
            g.tmux("paste-buffer", "-r", "-d", "-b", key, "-t", panel, key="watchdog")
        finally:
            g.tmux("delete-buffer", "-b", key, check=False, key="watchdog")


def clean_watchdog(rec, panel, info):
    if info is None and not os.path.lexists(wd_record()):
        return
    g.ensure(info and watchdog_credentials() == info and os.path.lexists(wd_record())
             and json.loads(private_read(wd_record())[1]) == binding(rec, panel, info),
             "Unconfirmed Watchdog submission. Kept setup files.")
    (g.DATA / ".watchdog-setup").unlink()
    wd_record().unlink()
    print("[WD] Fresh heartbeat verified. Removed temporary setup data.")


def token_pane(guard, rec, expected):
    if guard.role != "monitor" or not verified(guard, rec):
        return None
    if expected == TOKEN and os.path.lexists(PROFILE):
        return None
    code, panel = g.console_line(guard, rec, unattended=True)
    return panel if code == expected and panel and re.fullmatch(r"%[0-9]+", panel) else None


def send_answer(guard, rec, expected, info, panel=None, manual_chat=None):
    """Paste one exact answer into the verified detached BotClient prompt."""
    import secrets
    if expected not in (TOKEN, CHAT):
        return False
    with g.lock():
        current = token_pane(guard, rec, expected)
        if not current or (panel and panel != current) or credentials() != info:
            return False
        panel = current
        prior = receipt()
        same = prior and prior["binding"] == binding(rec, panel, info)
        if expected == TOKEN:
            if not info or same or manual_chat is not None:
                return False
            answer = info[1][0]
        elif same and prior["stage"] == "token" and info:
            answer = info[1][1]
        elif not same and manual_chat and valid_chat(manual_chat):
            if info and info[1][1] != manual_chat:
                return False
            answer = manual_chat
        else:
            return False
    time.sleep(0.20)
    with g.lock():
        def unchanged():
            return (token_pane(guard, rec, expected) == panel and credentials() == info
                    and receipt() == prior)
        if not unchanged():
            return False
        key = "duo-" + secrets.token_hex(12)
        try:
            # Only stdin carries the value. No values in argv, shell, environment or log.
            cp = subprocess.run(g.server("monitor") + ["load-buffer", "-b", key, "-"],
                                input=answer.encode("ascii") + b"\r", stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5)
            if cp.returncode or not unchanged():
                return False
            g.tmux("paste-buffer", "-r", "-d", "-b", key, "-t", panel, key="monitor")
            record_answer(rec, panel, info, "token" if expected == TOKEN else "chat")
            return True
        finally:
            g.tmux("delete-buffer", "-b", key, check=False, key="monitor")


def bot_profile():
    try:
        st = PROFILE.lstat()
        return (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1
                and st.st_size > 0 and PROFILE.resolve(strict=True) == PROFILE)
    except (OSError, RuntimeError):
        return False


def console(guard, rec):
    code, panel = g.console_line(guard, rec, unattended=True)
    if code != CLEAR or not panel:
        return code, panel
    # In a detached session the cursor may be after a partially typed answer.
    # Such a line no longer exactly equals a prompt and must not imply readiness.
    key = guard.role
    meta = g.tmux("display-message", "-p", "-t", panel, FORMAT, key=key).stdout.split()
    if (len(meta) != 8 or meta[:6] != [str(rec["server"]), g.session_name(key), panel,
                                      str(rec["pid"]), "0", "0"] or not meta[-1].isdigit()):
        return "UNKNOWN", None
    row = meta[-1]
    line = g.tmux("capture-pane", "-p", "-t", panel, "-S", row, "-E", row, key=key).stdout
    if re.match(r"\s*(?:Profile name|(?:Input |Enter )?(?:Bot[ _-]?Token|"
                r"(?:Telegram )?Chat[ _-]?ID))\s*:", line, re.I):
        return "CHECK_CONSOLE", panel
    return code, panel


def cleanup(guard, rec, panel, info):
    with g.lock():
        g.ensure(verified(guard, rec) and bot_profile()
                 and console(guard, rec) == (CLEAR, panel),
                 "BotClient changed while confirming profile")
        result = receipt()
        if info or result:
            g.ensure(result == {"binding":binding(rec, panel, info), "stage":"chat"}
                     and credentials() == info, "Unconfirmed setup file kept")
            if info:
                INPUT.unlink()
            RECEIPT.unlink()
            print("[BOT] Verified profile. Removed temporary setup data.")


def trial(role):
    guard, rec = inspect_one(role)
    return dict(guard=guard, rec=rec, panel=None, sent={}, stable=None, prompt_since=None,
                last_hb_check=-10.0, info=credentials() if role == "monitor" else watchdog_credentials())


def advance(st, interactive):
    guard, rec = st["guard"], st["rec"]
    role, sent, info = guard.role, st["sent"], st["info"]
    now = time.monotonic()
    with g.lock():
        g.ensure(verified(guard, rec), "Process or mode changed")
        code, panel = console(guard, rec)
    if panel:
        g.ensure(st["panel"] in (None, panel), "Pane changed")
        st["panel"] = panel
    if code != CLEAR:
        st["stable"] = None
    if not panel or code in ("UNKNOWN", "CHECK_CONSOLE"):
        if st["prompt_since"] is None:
            st["prompt_since"] = now
        g.ensure(now - st["prompt_since"] < 10, "Unknown prompt or attached pane")
        return None
    st["prompt_since"] = None
    if code in sent:
        g.ensure(now - sent[code] < 10, "Answer not accepted")
        return None
    if code == WD_NAME and role == "watchdog":
        name = guard.settings["MT_CORE_SERVER_NAME"]
        g.ensure(g.submit_watchdog_name(guard, rec, name), "Watchdog name prompt changed")
        sent[code] = time.monotonic()
        print("[WD] Profile name submitted once. Waiting for the Watchdog token prompt.")
        return None
    if code == WD_TOKEN and role == "watchdog":
        g.ensure(info is not None, "Select Configure Profiles to supply the Watchdog token")
        send_watchdog(guard, rec, panel, info)
        sent[code] = time.monotonic()
        print("[WD] Client token submitted once. Waiting for a fresh heartbeat.")
        return None
    if code == OBSCURED:
        raise RuntimeError("BOT_PROMPT_OBSCURED. No secret sent. A fresh BotClient prompt is required.")
    if role == "monitor" and code in (TOKEN, CHAT):
        manual = None
        if code == TOKEN:
            g.ensure(CHAT not in sent and not os.path.lexists(PROFILE), "Existing profile kept")
            g.ensure(info is not None, "BotClient requires setup input")
        if code == CHAT:
            proof = receipt()
            if proof != {"binding":binding(rec, panel, info), "stage":"token"}:
                g.ensure(interactive, "Unverified previous token")
                manual = approved_chat(info)
        g.ensure(send_answer(guard, rec, code, info, panel, manual),
                 "Unverified prompt or prior submission")
        sent[code] = time.monotonic()
        print("[BOT] Submitted " + ("token" if code == TOKEN else "private Chat ID") + " once.")
        return None
    g.ensure(code == CLEAR, "Unexpected setup prompt")
    if st["stable"] is None:
        st["stable"] = now
    if now - st["stable"] < 3:
        return None
    if role == "watchdog":
        if now - st["last_hb_check"] < 3:
            return None
        st["last_hb_check"] = now
        age = g.heartbeat_age(rec["pid"], rec)
        after = sent.get(WD_TOKEN, sent.get(WD_NAME))
        if age is None or age >= 95 or (after is not None and age > now - after + 1):
            return None
        return "HB=" + str(age) + "s"
    if not bot_profile():
        return None
    proof = receipt()
    # A profile file can appear between token entry and the private ID prompt.
    if proof and proof.get("stage") == "token":
        return None
    if info and not proof:
        raise RuntimeError("Unconfirmed existing profile. Setup input kept")
    return "profile=present"


def finish(interactive=False, seconds=145, roles=None):
    owner_check()
    os.umask(0o077)
    chosen = tuple(g.PAIR if roles is None else roles)
    states, errors, ready = {}, {}, {}
    for role in chosen:
        try:
            states[role] = trial(role)
        except Exception as exc:
            errors[role] = (str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__) + " during initial check"
    end = time.monotonic() + seconds
    progress = time.monotonic() + 15
    while time.monotonic() < end and len(ready) + len(errors) < len(chosen):
        for role, st in states.items():
            if role in errors or role in ready:
                continue
            before = time.monotonic()
            try:
                result = advance(st, interactive)
                if result:
                    ready[role] = result
                    print("[OBSERVED]", role, result)
            except Exception as exc:
                errors[role] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                print("[CHECK]", role, errors[role])
            if interactive and time.monotonic() - before > 5:
                end += time.monotonic() - before
        if len(ready) + len(errors) < len(chosen):
            if time.monotonic() >= progress:
                waiting = [r for r in chosen if r not in ready and r not in errors]
                print("[WAIT]", ", ".join(waiting), "up to", max(0, int(end-time.monotonic())), "s")
                progress = time.monotonic() + 15
            time.sleep(0.85)
    for role in chosen:
        if role in ready:
            st = states[role]
            try:
                guard, rec, panel = st["guard"], st["rec"], st["panel"]
                with g.lock():
                    g.ensure(verified(guard, rec) and
                             console(guard, rec) == (CLEAR, panel),
                             "Process or prompt changed before confirmation")
                if role == "watchdog":
                    age = g.heartbeat_age(rec["pid"], rec)
                    g.ensure(age is not None and 0 <= age < 95, "Heartbeat no longer current")
                    with g.lock():
                        g.ensure(verified(guard, rec) and console(guard, rec) == (CLEAR, panel),
                                 "Watchdog changed before cleanup")
                        clean_watchdog(rec, panel, st["info"])
                    ready[role] = "HB=" + str(age) + "s"
                else:
                    cleanup(guard, rec, panel, st["info"])
                print("[OK]", role, "PID=" + str(rec["pid"]), ready[role])
                continue
            except Exception as exc:
                errors[role] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        fallback = ("No fresh Watchdog heartbeat" if role == "watchdog" else
                    "BotClient profile or prompt not verified")
        action = ("MoonTrader " + role + " --attach" if role in states else "MoonTrader --status")
        print("[SEND]", role, errors.get(role, fallback), "|", action)
        errors.setdefault(role, fallback)
    print("Detach using Ctrl+B then D. Check the BotClient /help reply and the monitored cores.")
    return not errors and set(ready) == set(g.PAIR)


def duo():
    if not claim():
        return True
    owner_check()
    pending, launched = list(g.PAIR), []
    deadline = time.monotonic() + 55
    while pending and time.monotonic() < deadline:
        for role in pending.copy():
            try:
                status = run("/usr/bin/systemctl", "is-active", "mtguardian",
                             "moontrader-session-" + role, timeout=5)
                if status.splitlines() != ["active", "active"] or not g.server_pid(role):
                    continue
            except (OSError, RuntimeError, subprocess.SubprocessError):
                continue
            pending.remove(role)
            try:
                start_member(role)
                launched.append(role)
            except Exception as exc:
                print("[SEND]", role, "first launch failed", type(exc).__name__, "| MoonTrader --status")
        if pending:
            time.sleep(1)
    for role in pending:
        print("[SEND]", role, "service unavailable | MoonTrader --status")
    return finish(roles=launched)


def main():
    if not claim():
        return
    meta = json.loads(g.META.read_text())
    g.ensure(meta.get("user") == pwd.getpwuid(os.getuid()).pw_name and
             meta.get("role") == "core" and meta.get("guardian") is True,
             "Unexpected installation owner or mode")
    ready()
    status = run(LAUNCHER, "--status")
    print(status)
    g.ensure(status == "MTCore stopped", "Existing core or pending recovery")
    guard = g.Guardian("core")
    name = guard.settings["MT_CORE_SERVER_NAME"]
    g.ensure(re.fullmatch("[a-zA-Z0-9_-]{1,64}", name), "Invalid profile name")
    exe = g.HOME / "moontrader/MTCore"
    print(run("/usr/bin/ls", "-lh", str(exe)))
    g.ensure(guard.exe == exe and exe.is_file() and not exe.is_symlink() and os.access(exe, os.X_OK),
             "Unexpected or non-executable MTCore")
    g.ensure(guard.args == ["--no-update"] and guard.settings.get("MT_MANUAL_CORE") == "plain"
             and not os.path.lexists(g.STATE)
             and not os.path.lexists(g.HOME / ".config/moontrader-data"),
             "Settings changed or a profile or prior launch exists")
    # StandardInput=null keeps the new console in the existing tmux systemd unit.
    run(LAUNCHER, timeout=30)
    fill(guard, name.lower())


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--watchdog-input"]:
            watchdog_input_pipe()
        elif sys.argv[1:] in (["--duo"], ["--finish"], ["--prepare"]):
            os.umask(0o077)
            owner_check()
            with exclusive_wizard():
                if sys.argv[1] == "--prepare":
                    g.ensure(not os.path.lexists(PENDING), "Initial boot still pending")
                    prepare_inputs()
                elif sys.argv[1] == "--finish":
                    g.ensure(not os.path.lexists(PENDING), "Initial boot still pending")
                    if not finish(interactive=True):
                        sys.exit(2)
                elif not duo():
                    sys.exit(2)
        elif len(sys.argv) == 1:
            main()
        else:
            raise RuntimeError("Unknown first boot option")
    except Exception as exc:
        # Never include the contents of the pane, settings or subprocess stderr.
        reason = type(exc).__name__ if sys.argv[1:] else (str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
        sys.exit("First start stopped: " + reason + ". Check MoonTrader --status.")
