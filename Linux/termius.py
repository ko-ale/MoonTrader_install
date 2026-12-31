"""Generate one short clipboard block from the exact published Linux sources."""
import hashlib
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tests"))
import manifest

TEMPLATE = """(
/usr/bin/python3 -IB -c '
import hashlib,sys,urllib.request
rev,pin=sys.argv[1:3]
try: data=urllib.request.urlopen("https://raw.githubusercontent.com/ko-ale/MoonTrader_install/"+rev+"/Linux/launch.py",timeout=30).read(65536)
except OSError: sys.exit("[SEND] Cannot download launcher")
if hashlib.sha256(data).hexdigest()!=pin: sys.exit("[SEND] Launcher checksum mismatch")
del sys.argv[2]
exec(compile(data,"launch.py","exec"))
' @ARGS@
)
"""


def render(revision, mode, hosts):
    if not re.fullmatch("[0-9a-f]{40}", revision) or mode not in ("core", "duo"):
        raise ValueError("Expected a complete commit ID and a role")
    if not all(re.fullmatch("[A-Za-z0-9._-]{1,80}", host) for host in hosts):
        raise ValueError("Invalid host in pilot list")
    if not manifest.check():
        raise ValueError("Manifest is stale")
    pin = hashlib.sha256(manifest.ENTRY.read_bytes()).hexdigest()
    return TEMPLATE.replace("@ARGS@", " ".join((revision, pin, mode, *hosts)))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: termius.py <commit> core|duo [existing-host ...]")
    print(render(sys.argv[1], sys.argv[2], sys.argv[3:]), end="")
