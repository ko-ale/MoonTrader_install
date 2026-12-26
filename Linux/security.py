"""Root-only SSH, UFW and Fail2Ban operations for Debian/Ubuntu."""

import ast
import fcntl
import ipaddress
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

MAIN = Path("/etc/ssh/sshd_config")
DROP = Path("/etc/ssh/sshd_config.d/00-00-moontrader.conf")
JAIL = Path("/etc/fail2ban/jail.d/99-moontrader.local")
OLD = Path("/etc/fail2ban/jail.local")
UFW = [
    Path(p)
    for p in (
        "/etc/default/ufw",
        "/etc/ufw/ufw.conf",
        "/etc/ufw/user.rules",
        "/etc/ufw/user6.rules",
    )
]
BACKUPS = Path("/var/lib/moontrader/backups")
BOOT_REVERT = Path("/etc/systemd/system/mt-revert-boot.service")
HEADER = "# Managed by MoonTrader_install\n"
SSH = "/usr/sbin/sshd"
TIMEOUT = 300


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*cmd, check=True, **kwargs):
    return subprocess.run(
        cmd, check=check, text=True, stdout=subprocess.PIPE, timeout=40, **kwargs
    ).stdout.strip()


def active(name):
    return run("systemctl", "is-active", name, check=False) == "active"


def atomic(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data.encode())
            os.fchmod(f.fileno(), mode)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def backup(files):
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=BACKUPS))
    for p in files:
        require(not p.is_symlink() and (not p.exists() or p.is_file()), f"Unsafe path {p}")
        if p.exists():
            shutil.copy2(p, d / p.name)
    print("Backup", d, flush=True)
    return d


def restore(d, files):
    for p in files:
        src = d / p.name
        if src.exists():
            atomic(p, src.read_text(), stat.S_IMODE(src.stat().st_mode))
        else:
            p.unlink(missing_ok=True)


def port_number(v):
    require(re.fullmatch(r"[0-9]{1,5}", str(v)) and 1 <= int(v) <= 65535, "Invalid TCP port")
    return int(v)


@dataclass
class Session:
    user: str
    remote: str
    sport: int
    local: str
    port: int
    fingerprint: str
    login_start: int = 0

    def effective(self, port=None, user=None):
        target = f"user={user or self.user},addr={self.remote},host={self.remote},laddr={self.local},lport={port or self.port}"
        return run(SSH, "-T", "-C", target).splitlines()

    def check_key(self, lines):
        require("pubkeyauthentication yes" in lines, "SSH public keys disabled")
        if self.user == "root":
            require(
                not {"permitrootlogin no", "permitrootlogin forced-commands-only"}.intersection(
                    lines
                ),
                "Direct root SSH blocked",
            )
        entry = pwd.getpwnam(self.user)
        files = next((x.split()[1:] for x in lines if x.startswith("authorizedkeysfile ")), [])
        for name in files:
            if name == "none":
                continue
            path = Path(entry.pw_dir) / name.replace("%h", entry.pw_dir).replace(
                "%u", self.user
            ).replace("%U", str(entry.pw_uid))
            try:
                s = path.lstat()
            except FileNotFoundError:
                continue
            if (
                not stat.S_ISREG(s.st_mode)
                or s.st_mode & 0o022
                or s.st_uid not in (0, entry.pw_uid)
                or s.st_size > 2**20
            ):
                continue
            keys = run("ssh-keygen", "-E", "sha256", "-lf", str(path), check=False)
            if any(row.split()[1:2] == [self.fingerprint] for row in keys.splitlines()):
                return
        raise RuntimeError(f"{self.user}: current SSH key missing or unsafe in AuthorizedKeysFile")


def session():
    # sudo su often drops SSH_CONNECTION. Bind the login to an ancestor sshd PID,
    # its actual auth record, and the original source address and ephemeral port.
    pid = os.getpid()
    ancestors = []
    conn = None
    while pid > 1:
        proc = Path("/proc") / str(pid)
        name = (proc / "comm").read_text().strip()
        if name in ("sshd", "sshd-session", "sshd-auth"):
            ancestors.append(pid)
        for v in (proc / "environ").read_bytes().split(b"\0"):
            if v.startswith(b"SSH_CONNECTION="):
                conn = v.split(b"=", 1)[1].decode().split()
        pid = int(re.search(r"^PPid:\s+(\d+)", (proc / "status").read_text(), re.M)[1])
    require(
        conn and len(conn) == 4 and ancestors,
        "Open a fresh SSH session with your public key, then sudo su",
    )
    remote, sport, local, port = conn
    for addr in [remote, local]:
        ipaddress.ip_address(addr)
    loginuid = int(Path("/proc/self/loginuid").read_text())
    lines = run(
        "journalctl",
        "-b",
        "--no-pager",
        "-o",
        "json",
        "--output-fields=MESSAGE,_PID",
        *[f"_PID={p}" for p in ancestors],
    )
    pattern = rf"^Accepted publickey for ([a-zA-Z0-9._-]+) from {re.escape(remote)} port {port_number(sport)} ssh2: .*?(SHA256:[+/a-zA-Z0-9]+)"
    for line in reversed(lines.splitlines()):
        record = json.loads(line)
        message = record.get("MESSAGE")
        if isinstance(message, str) and (m := re.search(pattern, message)):
            break
    else:
        raise RuntimeError("Вход по ключу не подтверждён. Reconnect by SSH with an authorized key.")
    user = m[1]
    require(loginuid in (4294967295, pwd.getpwnam(user).pw_uid), "SSH user and loginuid differ")
    ticks = int(
        Path("/proc", str(int(record["_PID"])), "stat").read_bytes().rsplit(b") ", 1)[1].split()[19]
    )
    s = Session(user, remote, int(sport), local, port_number(port), m[2], ticks)
    effective = s.effective()
    s.check_key(effective)
    require(listening(s.port), f"SSH port {port} is not listening")
    return s


def listening(port):
    return bool(run("ss", "-H", "-ltn", "sport", "=", str(port)))


def verify_ssh(s, port):
    run(SSH, "-t")
    for user in set([s.user, "root"]):
        lines = s.effective(port, user)
        require(
            [v for v in lines if v.startswith("port ")] == [f"port {port}"],
            "Unexpected SSH Port directives",
        )
        require(
            "passwordauthentication no" in lines
            and (
                "kbdinteractiveauthentication no" in lines
                or "challengeresponseauthentication no" in lines
            ),
            f"Password/interactive login still enabled for {user}",
        )
        require("permitrootlogin yes" not in lines, "Root SSH password policy not applied")
        if user == s.user:
            s.check_key(lines)
            require(
                any(
                    a in lines
                    for a in ("authenticationmethods any", "authenticationmethods publickey")
                ),
                "Custom multi-factor SSH configuration requires manual review",
            )


def fw_ok(port, udp):
    lines = run("ufw", "status", "verbose")
    return (
        "Status: active" in lines
        and "deny (incoming)" in lines
        and "allow (outgoing)" in lines
        and all(
            re.search(rf"^{p}/{proto}\s+ALLOW(?: IN)?\s", lines, re.M)
            for p, proto in [(port, "tcp"), (udp, "udp")]
        )
    )


def reload_sshd(socket_change):
    if socket_change:
        run("systemctl", "daemon-reload")
        run("systemctl", "restart", "ssh.socket", "ssh.service")
    else:
        # At boot ssh.service can still be idle behind ssh.socket. It then reads the new files itself.
        run("systemctl", "try-reload-or-restart", "ssh.service")


def change_lock(d):
    lock = (d / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX)
    return lock


def arm(d):
    """Revert on a timer in this boot, or during the next boot if the server restarts first."""
    command = ["/usr/bin/python3", "-I", str(d / "security.py"), "rollback"]
    atomic(
        BOOT_REVERT,
        HEADER
        + f"""[Unit]
Description=Revert unconfirmed MoonTrader SSH and UFW changes
After=ssh.service ssh.socket ufw.service
ConditionPathExists={d}/pending

[Service]
Type=oneshot
ExecStart={" ".join(command)}

[Install]
WantedBy=multi-user.target
""",
        0o644,
    )
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", BOOT_REVERT.name, stderr=subprocess.DEVNULL)
    run(
        "systemd-run",
        "--unit=mt-revert-" + d.name,
        f"--on-active={TIMEOUT}s",
        "--timer-property=AccuracySec=1s",
        *command,
    )


def disarm(d):
    run("systemctl", "stop", f"mt-revert-{d.name}.timer", check=False, stderr=subprocess.DEVNULL)
    if BOOT_REVERT.exists() and f"{d}/pending" in BOOT_REVERT.read_text():
        run("systemctl", "disable", BOOT_REVERT.name, check=False, stderr=subprocess.DEVNULL)
        BOOT_REVERT.unlink(missing_ok=True)


def rollback(d):
    with change_lock(d):
        if not (d / "pending").exists():
            return
        if (d / "confirmed").exists():
            (d / "pending").unlink()
            disarm(d)
            return
        print("Restoring SSH & UFW", d, flush=True)
        meta = json.loads((d / "pending").read_text())
        restore(d, [DROP, MAIN] if meta.get("main") else [DROP])
        try:
            reload_sshd(meta["socket"])
        finally:
            if not meta["ufw"]:
                run("ufw", "--force", "disable")
            restore(d, UFW)
            if meta["ufw"]:
                run("ufw", "reload")
        (d / "pending").unlink()
        disarm(d)


def confirm(d):
    s = session()
    with change_lock(d):
        require(
            (d / "pending").exists(), "Nothing to confirm. The change was reverted or confirmed."
        )
        meta = json.loads((d / "pending").read_text())
        require(
            s.user == meta["user"]
            and s.port == meta["port"]
            and s.login_start > meta["after"]
            and [s.remote, s.sport] != meta["from"],
            "Use a NEW connection on the selected port",
        )
        verify_ssh(s, s.port)
        require(fw_ok(s.port, meta["udp"]), "UFW check failed")
        # Finish here. The first terminal may already be gone.
        (d / "confirmed").touch()
        (d / "pending").unlink()
        disarm(d)
        print("SSH OK. The new settings are permanent.", flush=True)
        fail2ban(s.port, s.remote)
    print("Return to the first terminal. If it was closed, run the installer again to finish.")


def ssh_config(s, port):
    root = s.effective(port, "root")
    policy = next(v.split()[1] for v in root if v.startswith("permitrootlogin "))
    if policy == "yes":
        policy = "prohibit-password"
    ports = [v for v in s.effective() if v.startswith("port ")]
    require(
        ports == [f"port {s.port}"],
        "Multiple SSH ports or a socket override. Review sshd configuration.",
    )
    change_port = port != s.port
    if DROP.exists():
        require(DROP.read_text().startswith(HEADER), "Unmanaged SSH drop-in exists")
    managed = DROP.exists() and "\nPort " in DROP.read_text()
    config = (
        HEADER
        + "PasswordAuthentication no\nChallengeResponseAuthentication no\nPermitRootLogin "
        + policy
        + "\n"
    )
    if managed or change_port:
        config += f"Port {port}\n"
    return config


def explicit_port(text, old, new):
    directive = re.compile(r"^(\s*Port[ \t]+)" + str(old) + r"([ \t]*(?:#.*)?)$", re.M | re.I)
    if not directive.search(text):
        return text
    require(
        len(directive.findall(text)) == 1
        and not re.search(r"^\s*Match\s", text[: directive.search(text).start()], re.M | re.I),
        "Review explicit Port directives",
    )
    return directive.sub(lambda m: m[1] + str(new) + m[2], text)


def harden(s, port, udp, prompt):
    # A disconnected installer can leave an active rollback behind. Never
    # overwrite its boot unit or take an unconfirmed state as the new baseline.
    require(
        not BOOT_REVERT.exists() and not BOOT_REVERT.is_symlink(),
        "Check mt-revert-boot.service. Confirm the previous SSH change or wait for rollback.",
    )
    config = ssh_config(s, port)
    change = port != s.port
    main = MAIN.read_text()
    edited = explicit_port(main, s.port, port) if change else main
    if edited != main:
        config = config.replace(f"Port {port}\n", "")
    require(not change or not listening(port), "TCP port already in use")
    socket_change = change and active("ssh.socket")
    if socket_change:
        require(
            run("systemctl", "show", "ssh.service", "-p", "KillMode", "--value") == "process",
            "Cannot safely restart socket-activated sshd",
        )
    fw = run("ufw", "status", "verbose")
    enabled = "Status: active" in fw
    if enabled:
        require("allow (outgoing)" in fw, "Custom UFW outbound policy. Review manually.")
        for rule in fw.splitlines():
            if re.match(rf"^(?:{s.port}(?:/tcp)?|OpenSSH)\s", rule):
                require(
                    re.search(r"ALLOW IN\s+Anywhere", rule),
                    "Preserve source-restricted SSH rules manually",
                )
    if DROP.exists() and DROP.read_text() == config and fw_ok(port, udp):
        verify_ssh(s, port)
        run("systemctl", "enable", "ufw", stderr=subprocess.DEVNULL)
        return
    d = backup([DROP, *UFW] + ([MAIN] if edited != main else []))
    shutil.copy2(__file__, d / "security.py")
    meta = {
        "socket": socket_change,
        "ufw": enabled,
        "port": port,
        "udp": udp,
        "user": s.user,
        "from": [s.remote, s.sport],
        "main": edited != main,
    }
    atomic(d / "pending", json.dumps(meta))
    try:
        arm(d)
        if edited != main:
            atomic(MAIN, edited, stat.S_IMODE(MAIN.stat().st_mode))
        atomic(DROP, config, 0o644)
        verify_ssh(s, port)
        for p, proto in [(port, "tcp"), (udp, "udp")]:
            if not re.search(rf"^{p}/{proto}\s+ALLOW(?: IN)?\s", fw, re.M):
                require(
                    not re.search(rf"^{p}/{proto}\s+(DENY|REJECT|LIMIT)", fw, re.M),
                    "Custom UFW rule detected",
                )
                run("ufw", "allow", f"{p}/{proto}", "comment", "MoonTrader")
        run("ufw", "default", "deny", "incoming")
        run("ufw", "default", "allow", "outgoing")
        if not enabled:
            run("ufw", "--force", "enable")
        run("systemctl", "enable", "ufw", stderr=subprocess.DEVNULL)
        reload_sshd(socket_change)
        require(
            listening(port) and (not change or not listening(s.port)) and fw_ok(port, udp),
            "SSH listener or UFW mismatch",
        )
        meta["after"] = int(time.clock_gettime(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK"))
        atomic(d / "pending", json.dumps(meta))
        print(prompt, flush=True)
        print(
            f"ssh -p {port} {s.user}@<server>\n"
            + ("" if s.user == "root" else "sudo ")
            + f"/usr/bin/python3 -I {d}/security.py confirm",
            flush=True,
        )
        while not (d / "confirmed").exists():
            if not (d / "pending").exists():
                require((d / "confirmed").exists(), "SSH confirmation timed out")
            time.sleep(1)
        with change_lock(d):
            pass  # confirm() keeps the lock until the timer and Fail2Ban are settled
    except BaseException:
        rollback(d)
        raise
    if change:
        if re.search(rf"^{s.port}/tcp\s+ALLOW IN\s+Anywhere\s+# MoonTrader$", fw, re.M):
            run("ufw", "--force", "delete", "allow", f"{s.port}/tcp")
        print(f"Review the old {s.port}/tcp rule in UFW and your cloud firewall.")


BROKEN = "[sshd],\nport = ssh,\nfindtime = 3600,\nmaxretry = 3,\nbantime = 86400"


def repair_old(text):
    if text.strip() == BROKEN:
        return BROKEN.replace(",\n", "\n") + "\n"
    require(
        not re.search(r"^\s*\[sshd\]\s*,", text, re.M),
        "Unknown malformed jail.local. Manual review required.",
    )
    return text


def check_jail(port):
    require(
        active("fail2ban") and run("systemctl", "is-enabled", "fail2ban") == "enabled",
        "Fail2Ban not enabled and active",
    )
    run("fail2ban-client", "status", "sshd", stderr=subprocess.DEVNULL)
    for name, value in [("maxretry", "3"), ("findtime", "3600"), ("bantime", "86400")]:
        require(run("fail2ban-client", "get", "sshd", name) == value, "Fail2Ban mismatch " + name)
    actions = run("fail2ban-client", "get", "sshd", "actions").splitlines()[1:]
    require(
        any(
            run("fail2ban-client", "get", "sshd", "action", a.strip(), "port", check=False)
            == str(port)
            for a in actions
            if a.strip()
        ),
        "Fail2Ban action does not match SSH port",
    )
    print("Fail2Ban sshd OK (3 / 3600 / 86400)", run("fail2ban-client", "get", "sshd", "ignoreip"))


def ignored(text):
    """Addresses from `fail2ban-client -d`, i.e. the merged configuration, not the live jail."""
    result = []
    for line in text.splitlines():
        if line.startswith("['set', 'sshd', 'addignoreip'"):
            result += ast.literal_eval(line)[3:]
    return result


def fail2ban(port, remote):
    # The administrator has just proved the key from this address. Never lock it out.
    address = ipaddress.ip_address(remote)
    address = str(getattr(address, "ipv4_mapped", None) or address)
    before = OLD.read_text() if OLD.exists() else ""
    after = repair_old(before)
    require(not JAIL.exists() or JAIL.read_text().startswith(HEADER), "Unmanaged Fail2Ban drop-in")
    d = backup([OLD, JAIL])
    was_active = active("fail2ban")
    was_enabled = run("systemctl", "is-enabled", "fail2ban", check=False) == "enabled"
    old_jail = JAIL.read_text() if JAIL.exists() else ""
    managed = re.search(r"^ignoreip = (.*)$", old_jail, re.M)
    config = (
        HEADER
        + f"[sshd]\nenabled = true\nbackend = systemd\nport = {port}\nmaxretry = 3\nfindtime = 3600\nbantime = 86400\n"
    )
    changed = False
    try:
        if before != after:
            atomic(OLD, after)
        # Read ignoreip from the other files first, our own line would hide it.
        atomic(JAIL, config, 0o644)
        keep = ignored(run("fail2ban-client", "-d")) + (managed[1].split() if managed else [])
        config += "ignoreip = " + " ".join(dict.fromkeys([*keep, address])) + "\n"
        atomic(JAIL, config, 0o644)
        run("fail2ban-client", "-t")
        if was_active and was_enabled and before == after and old_jail == config:
            check_jail(port)
            return
        changed = True
        run("systemctl", "enable", "fail2ban")
        run("systemctl", "restart", "fail2ban")
        for n in range(20):
            try:
                check_jail(port)
                return
            except (subprocess.CalledProcessError, RuntimeError):
                if n == 19:
                    raise
                time.sleep(1)
    except BaseException:
        restore(d, [OLD, JAIL])
        if changed:
            run("systemctl", "restart" if was_active else "stop", "fail2ban", check=False)
            if not was_enabled:
                run("systemctl", "disable", "fail2ban", check=False)
        raise


if __name__ == "__main__":
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", LC_ALL="C")
    require(os.geteuid() == 0, "root required")
    {"rollback": rollback, "confirm": confirm}[sys.argv[1]](Path(__file__).resolve().parent)
