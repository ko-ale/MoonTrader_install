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
d34e5ae1886fd900e71fd7b369fc1bfee9c37020a6d921346b5183c49f6d780e  install.py
bc0e980f6d07f85c1261085be902b057e34c1afcb74635d38fe922663e9fcbc3  security.py
abe256d5ac375958b94f2196ce4237d5cae570fabeac7505316b62fc42048325  guardian.py
4bdb3a0f920d58b13478d0cf4b901e8254e89dee1aea3586f6f3a683ae16231b  release.py
f6c30f5352758ffa54040ba29ae3338a43c05d1291a8bb8281acb0aa05f1facd  mt_health.py
SHA256
    chmod 644 ./*.py
    chmod 755 "$work"
    /usr/bin/python3 -I -B "$work/install.py" "$@"
}
