"""Refresh the master bootstrap after edits to any Linux module."""

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"
modules = ["install.py", "security.py", "guardian.py", "release.py", "mt_health.py"]


def rendered():
    pre, rest = SCRIPT.read_text().split("<<'SHA256'\n")
    _, end = rest.split("SHA256\n")
    rows = "".join(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() + "  " + p + "\n" for p in modules
    )
    return pre + "<<'SHA256'\n" + rows + "SHA256\n" + end


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(int(SCRIPT.read_text() != rendered()))
    SCRIPT.write_text(rendered())
