"""Authenticated entry point for the two Linux shortcuts. The caller pins this file and the commit."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import urllib.request

MANIFEST = "05f59a9fa723b7f1ff61346abeab112520615cb9561eca9ea4e696ef6213dc76"
FILES = ("firstboot.py", "guardian.py", "install.sh", "maintenance.py", "mt_health.py", "policy.py")
META = Path("/etc/moontrader/install.json")
RAW = "https://raw.githubusercontent.com/ko-ale/MoonTrader_install"
PYTHON = "/usr/bin/python3"


class Problem(RuntimeError):
    pass


def require(condition, why):
    if not condition:
        raise Problem(why)


def fetch(revision, filename, digest):
    require(re.fullmatch("[0-9a-f]{40}", revision), "Invalid revision")
    require(filename in (*FILES, "SHA256SUMS"), "Invalid filename")
    url = f"{RAW}/{revision}/Linux/{filename}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        require(resp.geturl() == url and resp.status == 200, "Unexpected response for " + filename)
        data = resp.read(512 * 1024)
    require(hashlib.sha256(data).hexdigest() == digest, "Checksum mismatch for " + filename)
    return data


def download(folder, revision):
    manifest = fetch(revision, "SHA256SUMS", MANIFEST)
    lines = manifest.decode("ascii").splitlines()
    require(len(lines) == len(FILES), "Incomplete manifest")
    for line, filename in zip(lines, FILES):
        require(re.fullmatch(r"[a-f0-9]{64}  " + re.escape(filename), line), "Invalid manifest")
        data = fetch(revision, filename, line[:64])
        if filename.endswith(".py"):
            compile(data, filename, "exec")
        with (folder / filename).open("xb") as file:
            file.write(data)
    with (folder / "SHA256SUMS").open("xb") as file:
        file.write(manifest)


def existing(mode, host, pilots):
    if not os.path.lexists(META):
        return False
    if host not in pilots:
        print("[SKIP]", host, "existing host outside pilot")
        return None
    require(META.is_file() and not META.is_symlink() and META.stat().st_uid == 0
            and not META.stat().st_mode & 0o022 and META.stat().st_size < 32768,
            "Check installation metadata")
    if json.loads(META.read_bytes()).get("role") != mode:
        print("[SKIP]", host, "different role")
        return None
    return True


def operate(mode, host, installed, invoke):
    if not installed:
        print("[FRESH]", host, mode, "Ubuntu 24.04. APT updates become manual. One reboot.")
        print("Only for an empty VPS. Do not broadcast this shortcut.")
        if input("Type INSTALL to proceed, Enter cancels > ").strip() != "INSTALL":
            return 0
        require(not os.path.lexists(META), "Existing installation detected")
        return invoke("/bin/bash", "--noprofile", "--norc", "./install.sh", "--" + mode + "-setup")

    def maintenance(action):
        return invoke(PYTHON, "-IB", "-u", "maintenance.py", mode, action)

    print("[EXISTING]", host, mode, "No package, APT, application binary or reboot changes.")
    print("Detach application consoles with Ctrl+B then D. Do not share tokens.")
    ok = maintenance("check") == 0
    if not ok and mode != "duo":
        return 1
    if ok:
        print("Update existing installation [U]")
        print("  Update Guardian and first-boot helper. Guardian may restart briefly.")
    if mode == "duo":
        print("Configure Profiles [P]")
        print("  Configure Watchdog and BotClient without updating Guardian.")
        if ok:
            print("  Updating also runs profile setup. Both paths ask for required inputs first.")
    print("Exit [Q]")
    choices = (["U"] if ok else []) + (["P"] if mode == "duo" else [])
    answer = input("Choose a letter, Enter exits > ").strip().upper()
    if answer in ("", "Q"):
        return 0
    require(answer in choices, "Invalid choice")
    if mode == "duo" and maintenance("prepare") != 0:
        return 1
    if answer == "U" and maintenance("upgrade") != 0:
        return 1
    if mode == "duo":
        return maintenance("finish")
    print("[NEXT] Repeat the check in three minutes. Confirm heartbeat and unchanged application PID.")
    return 0


def main(revision, mode, *pilots):
    require(mode in ("core", "duo"), "Select core or duo")
    require(os.geteuid() == 0 and sys.stdin.isatty() and sys.stdout.isatty(), "Use direct root SSH")
    require(not (os.getenv("TMUX") or os.getenv("STY")), "Detach tmux/screen first")
    require(Path("/run/systemd/system").is_dir() and re.search(
        r'^VERSION_ID="?24\.04"?$', Path("/usr/lib/os-release").read_text(), re.M)
        and re.search(r'^ID="?ubuntu"?$', Path("/usr/lib/os-release").read_text(), re.M),
        "Expected Ubuntu 24.04 with systemd")
    host = socket.gethostname()
    require(re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", host), "Check hostname")
    installed = existing(mode, host, pilots)
    if installed is None:
        return 0
    print("[VERIFY]", host, mode, revision[:12], flush=True)
    env = dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME="/root", LANG="C.UTF-8", LC_ALL="C.UTF-8",
               USER="root", LOGNAME="root", TERM=os.getenv("TERM", "xterm-256color"),
               SSH_CONNECTION=os.getenv("SSH_CONNECTION", ""))
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="mt-release.", dir="/tmp") as name:
        folder = Path(name) / "Linux"
        folder.mkdir(mode=0o700)
        download(folder, revision)

        def invoke(*args):
            return subprocess.run(args, cwd=folder, env=env).returncode

        require(not invoke("/bin/bash", "-n", "./install.sh"), "Invalid install.sh")
        require(existing(mode, host, pilots) is installed, "Installation changed")
        return operate(mode, host, installed, invoke)


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[1:]))
    except (KeyboardInterrupt, EOFError):
        sys.exit("[SEND] Interrupted. Check current status before retrying.")
    except Exception as exc:
        sys.exit("[SEND] " + (str(exc) if isinstance(exc, Problem) else type(exc).__name__))
