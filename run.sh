#!/usr/bin/env bash
# Launch the Contact List app
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$APP_DIR/venv"
OLD_VENV="$VENV_DIR.old"
BUILDING="$VENV_DIR.building"      # exists only while a venv is being built

# One start at a time from here to the end of the dependency check: a second one
# would find the first one's half-built venv. The lock is on this script itself, so
# it leaves no file behind; macOS has no flock and goes without.
exec 9<"$APP_DIR/run.sh"
locked=0
if command -v flock >/dev/null 2>&1; then
    if flock -n 9; then
        locked=1
    else
        echo "Another start is setting up the app -- waiting for it..."
        if flock -w 600 9; then locked=1; fi
    fi
fi

# The app needs Python 3.12 (DESIGN.md §2). True when the given python has it.
new_enough() {
    "$1" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null
}

# A distro upgrade from 3.13 to 3.14 leaves a venv whose python runs, as 3.14, and
# looks for its packages in a folder that is not there.
venv_works() {
    new_enough "$VENV_DIR/bin/python" && "$VENV_DIR/bin/python" -c \
        'import os, sys, sysconfig; sys.exit(not os.path.isdir(sysconfig.get_path("purelib")))' \
        2>/dev/null
}

# Drop a half-built venv, and put the old one back if there is one. The mark goes
# before the old one returns, so a stop in between cannot get that one deleted.
undo_build() {
    rm -rf "$VENV_DIR"
    rm -f "$BUILDING"
    [ ! -d "$OLD_VENV" ] || mv "$OLD_VENV" "$VENV_DIR"
}

# Still marked: the last build was cut off, by a power cut for example. Without the
# lock it could be another start's build, still going, so it is left alone.
if [ -e "$BUILDING" ] && [ "$locked" -eq 1 ]; then undo_build; fi

# The tray icon's appindicator backend imports `gi` (PyGObject), a distro package
# with no binary wheel — so the venv must be able to see the system one (CL-0057).
# Two ways an existing venv can be unusable, and neither is "the directory is
# missing": include-system-site-packages is fixed at creation, so a venv predating
# this change can never gain it; and a venv whose base interpreter was removed by a
# distro Python upgrade still looks present while being unable to run at all.
if [ -d "$VENV_DIR" ] && {
       ! grep -q '^include-system-site-packages = true' "$VENV_DIR/pyvenv.cfg" 2>/dev/null ||
       ! venv_works
   }; then
    echo "Rebuilding the app's Python environment (needed once after an update)..."
    # Kept until the new one is ready, so a rebuild that fails, offline for
    # example, does not leave the app unable to start (CL-0180).
    rm -rf "$OLD_VENV"
    mv "$VENV_DIR" "$OLD_VENV"
fi

build_venv() {
    # --system-site-packages makes pip treat distro packages as already installed,
    # so a plain install would leave the app running on the distro's Flask/Pillow
    # instead of our pinned ones. --ignore-installed forces OURS into the venv;
    # `gi` isn't in requirements.txt so it stays borrowed from the system. One-time
    # cost — the daily sync below stays a no-op.
    new_enough python3 && : >"$BUILDING" &&
        python3 -m venv --system-site-packages "$VENV_DIR" &&
        "$VENV_DIR/bin/pip" install --quiet --ignore-installed \
            --retries 1 --timeout 10 -r "$APP_DIR/requirements.txt"
}

if [ ! -d "$VENV_DIR" ]; then
    # Ctrl-C has its own trap: pip turns it into an ordinary failure, after which
    # this script would carry on and start the app.
    trap undo_build EXIT
    trap 'exit 130' INT TERM HUP
    if build_venv; then
        rm -f "$BUILDING"
        trap - EXIT INT TERM HUP
        rm -rf "$OLD_VENV"
    else
        trap - EXIT INT TERM HUP
        undo_build
        if ! venv_works; then
            if ! new_enough python3; then
                echo "error: Contact List needs Python 3.12 or newer, and python3 here is older or missing." >&2
                exit 1
            fi
            echo "error: could not set up the app's Python environment (offline?)." >&2
            exit 1
        fi
        echo "warning: could not rebuild the app's Python environment (offline?) -- starting with the old one." >&2
    fi
fi

# Sync dependencies on the first launch of each day, and on any launch after
# requirements.txt or the venv changed, so a pulled update (e.g. the new pystray
# dep for the tray icon) installs even into an existing venv. The check takes
# about two seconds, so a launch already covered by today's skips it (CL-0222).
# Not "until requirements.txt changes": security fixes would stop arriving.
#
# --upgrade --upgrade-strategy eager moves every requirement AND the libraries
# they pull in (werkzeug, urllib3, ...) to the newest release, so a
# security fix reaches an old venv (DESIGN.md §3: dependencies track latest).
# Without it pip keeps any installed version that satisfies requirements.txt,
# and those floors say nothing about the pulled-in libraries (CL-0136). --retries
# and --timeout keep an offline launch quick.
# Offline, pip prints a "Retrying" warning per package and still exits 0, so its
# output is shown only when it fails, and such a launch does not count as today's
# check.
#
# A requirement with no copy inside the venv is installed with --ignore-installed,
# as at creation above: otherwise pip counts the distro's copy as installed and a
# dependency added later runs on the distro's version (CL-0078). One with a venv
# copy needs no flag -- the venv's site-packages comes first, so pip upgrades it.
#
# Failure here is a warning, not a stop: the venv already holds what the app
# needed yesterday, so being offline must not stop it starting (CL-0078).
SYNC_STAMP="$VENV_DIR/.last-dependency-check"
sync_key="$(date +%F) $(cat "$APP_DIR/requirements.txt" "$VENV_DIR/pyvenv.cfg" | cksum)"
if [ "$(cat "$SYNC_STAMP" 2>/dev/null)" != "$sync_key" ]; then
    sync_ok=1
    # tr 'A-Z_.' 'a-z--' puts a package name in its PEP 503 form (lower case,
    # "_" and "." as "-"), so pip's spelling and requirements.txt's compare.
    local_pkgs=$("$VENV_DIR/bin/pip" list --local --format=freeze 2>/dev/null \
                 | cut -d= -f1 | tr 'A-Z_.' 'a-z--') || sync_ok=0
    missing=()
    while IFS= read -r req; do
        name=$(printf '%s' "$req" | sed -E 's/[[:space:]<>=~!;[].*//' | tr 'A-Z_.' 'a-z--')
        grep -qx -- "$name" <<<"$local_pkgs" || missing+=("$req")
    done < <(grep -Ev '^[[:space:]]*(#|$)' "$APP_DIR/requirements.txt")
    if [ "${#missing[@]}" -gt 0 ]; then
        "$VENV_DIR/bin/pip" install --quiet --ignore-installed \
            --retries 1 --timeout 10 "${missing[@]}" || sync_ok=0
    fi
    if ! pip_out=$("$VENV_DIR/bin/pip" install --quiet --upgrade --upgrade-strategy eager \
                       --retries 1 --timeout 10 -r "$APP_DIR/requirements.txt" 2>&1); then
        printf '%s\n' "$pip_out" >&2
        sync_ok=0
    fi
    if [ "$sync_ok" -eq 0 ]; then
        echo "warning: could not update dependencies (offline?) -- starting with the ones already installed." >&2
    elif ! grep -q Retrying <<<"$pip_out"; then
        # Not written, on a full disk for example: the next start checks again.
        { printf '%s\n' "$sync_key" >"$SYNC_STAMP"; } 2>/dev/null || true
    fi
fi

# Run the app. launcher.py owns the tray, and owns the only two browser-opens left:
# the single-instance hand-off, and the fallback when the tray fails to appear
# (CL-0060). A normal launch opens nothing, so don't add an xdg-open here.
cd "$APP_DIR"
exec 9<&-       # the app must not hold the lock while it runs
exec "$VENV_DIR/bin/python" launcher.py
