"""Install user-owned files with the privileges of the MoonTrader operator."""

import hashlib
import json
import os
import platform
import shlex
import shutil
import stat
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guardian as g


def directory():
    # Keep case-sensitive legacy paths. Never guess between two live copies.
    options = [p for p in (g.HOME / "moontrader", g.HOME / "MoonTrader") if p.exists()]
    g.ensure(len(options) <= 1, "Ambiguous MoonTrader paths")
    return options[0] if options else g.HOME / "moontrader"


def probe():
    if g.SETTINGS.is_symlink():
        raise RuntimeError("Symlinked settings require manual review")
    if g.SETTINGS.exists():
        values = g.parse_settings(g.SETTINGS.read_text())
        args = shlex.split(values.get("MT_CORE_ARGS", ""))
        role = values.get("MT_ROLE", "core")
        if role != "duo" and "--watchdog-mode" in args:
            role = "watchdog"
        for member in g.members(role):
            g.arguments(values, member)
        present = all(g.binary(values, member).is_file() for member in g.members(role))
        return {"role": role, "binary": present, "settings": True}
    root = directory()
    return {
        "role": None,
        "binary": (root / "MTCore").is_file() or (root / "BotClient/BotClient").is_file(),
        "settings": False,
    }


def initialize(opts):
    if g.SETTINGS.exists():
        g.ensure(not g.SETTINGS.is_symlink() and g.SETTINGS.is_file(), "Unsafe settings")
        g.ensure(probe()["role"] == opts["role"], "Role mismatch")
        g.SETTINGS.chmod(0o600)
        return
    root = directory()
    values = dict(
        MT_ROLE=opts["role"],
        MT_CORE_DIR=str(root),
        MT_DEFAULT_PROFILE_CONFIG=str(g.HOME / ".config/moontrader-data/data/default.profile"),
        MT_CORE_ARGS={
            "core": "--no-update",
            "watchdog": "--watchdog-mode --no-update",
            "duo": "--watchdog-mode --no-update",
            "monitor": "",
        }[opts["role"]],
        MT_CORE_SERVER_NAME=opts["name"],
        TG_API_TOKEN=opts["token"],
        TG_CHAT_ID=opts["chat"],
    )
    if opts["role"] == "duo":
        values["BOT_CLIENT_ARGS"] = ""
    g.ensure(all("\n" not in v and "\r" not in v for v in values.values()), "Invalid settings")
    g.write_private(g.SETTINGS, "".join(k + "=" + shlex.quote(v) + "\n" for k, v in values.items()))


def download(url, dest):
    if not url:
        arch = {"x86_64": "x86_64", "aarch64": "arm64"}[platform.machine()]
        url = f"https://cdn3.moontrader.com/beta/linux-{arch}/MoonTrader-linux-{arch}.tar.xz"
    g.ensure(urllib.parse.urlparse(url).scheme == "https", "Only HTTPS archives supported")

    class HTTPS(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            g.ensure(urllib.parse.urlparse(newurl).scheme == "https", "Refusing HTTP redirect")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    with urllib.request.build_opener(HTTPS()).open(url, timeout=90) as r, dest.open("xb") as f:
        for i in range(513):
            part = r.read(1024 * 1024)
            if not part:
                return
            g.ensure(i < 512, "Archive exceeds 512 MiB")
            f.write(part)


def unpack(src, dest, role):
    # No extractall, link following, device files, setuid bits or absolute names.
    size = 0
    with tarfile.open(src, "r:xz") as tar:
        for i, item in enumerate(tar):
            path = Path(item.name)
            size += item.size
            g.ensure(
                i < 20000
                and 0 <= item.size
                and size <= 2 * 1024**3
                and not path.is_absolute()
                and ".." not in path.parts,
                "Invalid archive member or size",
            )
            out = dest / path
            if item.isdir():
                out.mkdir(parents=True, exist_ok=True)
                continue
            g.ensure(
                item.isreg() and not item.issparse(), "Unexpected archive link or special file"
            )
            out.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(item) as f, out.open("xb") as target:
                shutil.copyfileobj(f, target)
            out.chmod(0o700 if item.mode & 0o111 else 0o600)
    for member in g.members(role):
        exe = g.binary({"MT_CORE_DIR": str(dest)}, member)
        g.ensure(exe.is_file(), f"Missing {member} executable in archive")
        with exe.open("rb") as f:
            ident = f.read(20)
        machine = {"x86_64": 62, "aarch64": 183}[platform.machine()]
        g.ensure(
            ident[:6] == b"\x7fELF\x02\x01" and int.from_bytes(ident[18:20], "little") == machine,
            "Invalid executable architecture",
        )
        exe.chmod(0o700)


def preserve(old, new):
    # Keep files absent from the distribution, including local BotClient data.
    for p in old.iterdir():
        q = new / p.name
        g.ensure(not p.is_symlink(), "Review links inside old installation before updating")
        if p.is_dir():
            q.mkdir(exist_ok=True)
            preserve(p, q)
        else:
            g.ensure(stat.S_ISREG(p.stat().st_mode), "Unexpected special file")
            if not q.exists():
                shutil.copy2(p, q)


def require_stopped():
    g.ensure(not g.processes(), "Stop all MoonTrader processes before replacing binaries")
    for key in (None, *g.PAIR):
        g.ensure(not g.pane(key), "Close the MoonTrader tmux session before replacing binaries")
        state = g.read_state(key)
        if state.pop("running", None):
            # No process and no pane. The record is stale and must not start the new version.
            g.save(state, key)
            print("Cleared stale state / " + (key or "single role"))


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for part in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest()


def deploy(opts):
    role = opts["role"]
    settings = g.parse_settings(g.SETTINGS.read_text())
    root = Path(settings["MT_CORE_DIR"])
    g.ensure(
        root.is_absolute()
        and not root.is_symlink()
        and root.resolve().parent == g.HOME.resolve()
        and root.name in ("moontrader", "MoonTrader"),
        "Custom install path requires manual binary update",
    )
    require_stopped()
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".mt-update-") as tmp:
        path = Path(tmp)
        stage = path / "new"
        stage.mkdir()
        download(opts.get("url"), path / "download")
        digest = checksum(path / "download")
        print("Archive SHA-256", digest)
        g.ensure(opts.get("sha256") in (None, "", digest), "Archive SHA-256 mismatch")
        unpack(path / "download", stage, role)
        if root.exists():
            preserve(root, stage)
        require_stopped()
        backup = None
        if root.exists():
            backup = Path(tempfile.mkdtemp(dir=root.parent, prefix=".moontrader-backup-")) / "old"
            root.rename(backup)
        try:
            stage.rename(root)
        except BaseException:
            if backup:
                backup.rename(root)
            raise
        if backup:
            print("Previous binaries", backup)


def main(opts):
    os.umask(0o077)
    if opts["action"] == "probe":
        print(json.dumps(probe()))
        return
    g.ensure(not g.DATA.is_symlink(), "Review symlinked MTGuardian directory")
    g.DATA.mkdir(mode=0o700, exist_ok=True)
    g.DATA.chmod(0o700)
    with g.lock():
        existing = g.SETTINGS.exists()
        initialize(opts)
        try:
            if opts["action"] == "binary":
                deploy(opts)
        except BaseException:
            if not existing:
                g.SETTINGS.unlink(missing_ok=True)
            raise
        values = g.parse_settings(g.SETTINGS.read_text())
        for member in g.members(opts["role"]):
            exe = g.binary(values, member)
            g.ensure(exe.is_file(), "Selected role binary not found")
            if not os.access(exe, os.X_OK):
                g.ensure(not exe.is_symlink(), "Review binary symlink")
                exe.chmod(0o700)


if __name__ == "__main__":
    try:
        main(json.load(sys.stdin))
    except Exception as e:
        sys.exit(str(e) if isinstance(e, RuntimeError) else "Release failed: " + type(e).__name__)
