#!/usr/bin/env bash
# One-time local setup: install a Windows Python into the Wine prefix and the
# app deps + PyInstaller, so build-windows.sh can produce a real Windows .exe on
# Linux. This is a LOCAL PRE-FLIGHT to catch packaging errors — the shipped .exe
# is built on the native Windows CI runner (see .github/workflows/release.yml).
#
# Requires: wine (tested with wine 12.0-rc1). If the silent installer stalls, run it
# once interactively: wine packaging/.tools/python-<PYVER>-amd64.exe
set -euo pipefail
cd "$(dirname "$0")/.."

# The Python release.yml builds the shipped .exe on: move the two together.
PYVER="3.15.3"
INST="python-${PYVER}-amd64.exe"
TOOLS="packaging/.tools"
mkdir -p "$TOOLS"

command -v wine >/dev/null 2>&1 || { echo "wine is not installed" >&2; exit 1; }

# The installer is run, so pin it, to the SHA-256 on python.org's page for the
# release (CL-0078). Verified on EVERY run, so a cached copy is checked too --
# build-linux.sh's pattern.
INST_SHA256="fe13ff24929b14629d05df373260205465162c847e940ecd00afe7a30b182403"

# --retry/-m give the one-time ~35 MB download resilience + a hard timeout (no
# silent -s, so progress is visible for a slow fetch).
[ -f "$TOOLS/$INST" ] || \
  curl -fL --retry 3 -m 300 "https://www.python.org/ftp/python/${PYVER}/${INST}" -o "$TOOLS/$INST"
if ! echo "${INST_SHA256}  $TOOLS/$INST" | sha256sum -c -; then
  # Delete the bad copy, or every later run fails on it (CL-0110).
  rm -f "$TOOLS/$INST"
  echo "Checksum mismatch: deleted $TOOLS/$INST. Run again to download a fresh copy." >&2
  exit 1
fi

# Silent, PER-USER install (InstallAllUsers=0): inside a Wine prefix a per-user
# install needs no elevated "admin", lands in the prefix's user AppData, and puts
# python.exe on PATH via PrependPath — verified sufficient for `wine python`.
wine "$TOOLS/$INST" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0
# An older Python left in the prefix must not be the one that builds.
wine python -c "import platform, sys; sys.exit(platform.python_version() != '${PYVER}')" || {
  echo "wine python is not ${PYVER}: remove the other Python from the Wine prefix" >&2; exit 1; }
wine python -m pip install --upgrade pip
# requirements.txt brings tzdata on Windows; contact-list.spec collects it on win32.
wine python -m pip install -r requirements.txt pyinstaller
echo "wine python + deps ready"
