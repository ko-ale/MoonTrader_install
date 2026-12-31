"""Regenerate and check the dependency hashes, including the pin in launch.py."""
import hashlib
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import launch

SCRIPT = ROOT / "install.sh"
ENTRY = ROOT / "launch.py"
SUMS = ROOT / "SHA256SUMS"


def rendered():
    rows = "".join(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() + "  " + name + "\n"
                   for name in launch.FILES)
    pin = hashlib.sha256(rows.encode("ascii")).hexdigest()
    source, count = re.subn(r'^MANIFEST = "[^"]+"$', 'MANIFEST = "' + pin + '"', ENTRY.read_text(), flags=re.M)
    if count != 1:
        raise ValueError("Check launch.py manifest declaration")
    return rows, source


def check():
    return (SUMS.read_bytes(), ENTRY.read_bytes()) == tuple(part.encode() for part in rendered())


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        sys.exit(0 if check() else "Refresh SHA256SUMS and launch.py")
    if sys.argv[1:]:
        sys.exit("usage: manifest.py [--check]")
    sums, entry = rendered()
    SUMS.write_text(sums)
    ENTRY.write_text(entry)
