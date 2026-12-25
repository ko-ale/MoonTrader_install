#!/usr/bin/env bash
# Keep the entire bootstrap in one shell construct. A truncated pipe cannot run it.
{
    set -euo pipefail
    if (( EUID != 0 )); then
        echo 'ERROR: root required. Run sudo su first.' >&2
        exit 1
    fi
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
    umask 077
    /usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 8))' ||
        { echo 'Python 3.8+ required' >&2; exit 1; }
    base=https://raw.githubusercontent.com/ko-ale/MoonTrader_install/master/Linux
    work=$(mktemp -d /tmp/moontrader-install.XXXXXXXX)
    trap 'rm -rf -- "$work"' EXIT
    cd "$work"
    while read -r hash file; do
        wget --no-config -q --https-only --timeout=30 --tries=3 -O "$file" "$base/$file" ||
            { echo "Download failed: $file" >&2; exit 1; }
        printf '%s  %s\n' "$hash" "$file" | sha256sum --check --status ||
            { echo "Version mismatch: $file. Download install.sh again." >&2; exit 1; }
    done <<'SHA256'
92f0e80bc74f2af8cc3fe0fbca489d164871fd2210d2f8f78785b052a3e3f474  install.py
cc1605405c32cbe32ba4ce270d2dc8c6dd4787744aeaa4b5cec2bdff92ed1e54  security.py
9531a61b7e504073346078fbe051e7fbd5f03f03cd3ba34e83d28eec6a5f8c17  guardian.py
ff1cfab1a10468bdf4042d9a63dc1f58aa2487ed0c2b880c8803b7c31cc4a63d  release.py
f6c30f5352758ffa54040ba29ae3338a43c05d1291a8bb8281acb0aa05f1facd  mt_health.py
SHA256
    chmod 644 ./*.py
    chmod 755 "$work"
    /usr/bin/python3 -I -B "$work/install.py" "$@"
}
