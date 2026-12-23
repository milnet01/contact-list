# PyInstaller recipe shared by all three OS builds.
# Run from the repo root: pyinstaller packaging/contact-list.spec
# onefile on Windows (single .exe); onedir elsewhere (wrapped by AppImage/.app).
import os
import sys

from PyInstaller.utils.hooks import collect_all

# PyInstaller exposes the .spec file's directory as the SPECPATH global but does
# NOT auto-resolve Analysis' relative source paths against it — bare relative
# paths resolve against the invoking CWD. So we anchor EVERY source path
# (entry script, datas, icons) on the repo root explicitly, making them resolve
# regardless of the CWD PyInstaller was invoked from.
ROOT = os.path.dirname(os.path.abspath(SPECPATH))  # noqa: F821 (injected by PyInstaller)

datas = [
    (os.path.join(ROOT, 'templates'), 'templates'),
    (os.path.join(ROOT, 'static'), 'static'),
    (os.path.join(ROOT, 'migrations'), 'migrations'),
    (os.path.join(ROOT, 'packaging', 'icon.png'), 'packaging'),
]
binaries = []
# pystray's Linux appindicator backend loads these GObject-Introspection
# namespaces dynamically at runtime, so PyInstaller's static scan misses them and
# doesn't collect their typelibs. DBus is the critical one: pystray/_util/
# notify_dbus.py does `gi.require_version('DBus', '1.0')`, and without the bundled
# DBus-1.0.typelib the tray dies with "Namespace DBus not available" and falls
# back to headless (CL-0052). Listing them makes PyInstaller's built-in gi hooks
# collect each namespace's typelib (+ libs). Harmless on Windows/macOS (no gi).
# build-linux.sh probes for the same namespaces and .github/workflows/release.yml
# apt-installs them: change all three together.
hiddenimports = [
    'gi.repository.DBus',
    # Both indicator namespaces, because build-linux.sh's pre-flight accepts
    # EITHER: it probes classic AppIndicator3 first and falls back to Ayatana.
    # Listing only Ayatana meant that on a host carrying the classic typelib the
    # probe passed, PyInstaller then could not resolve the hidden import, logged
    # a warning and exited 0 -- shipping a tray-less AppImage, which is the CL-0057
    # failure that pre-flight exists to prevent.
    'gi.repository.AppIndicator3',
    'gi.repository.AyatanaAppIndicator3',
]

# These load submodules dynamically and/or ship package data the import scan
# misses; collect_all gathers modules + data + dylibs. Finalise empirically:
# if a frozen run raises ModuleNotFoundError / missing-data, add the package here.
#
# Keep `google.auth` and `google.oauth2` listed: without them the frozen app has
# neither, and every Google sync page is a 500 (CL-0080). PyInstaller cannot find
# them itself: a distro `google` package, visible through run.sh's
# --system-site-packages (CL-0057), shadows the venv's, and `pathex` does not
# help. What ships them is collect_all's data half, which copies every .py file
# to be imported from disk.
for _pkg in ('googleapiclient', 'google_auth_oauthlib', 'google.auth',
             'google.oauth2', 'google_auth_httplib2', 'phonenumbers'):
    _d, _b, _h = collect_all(_pkg)
    datas += _d
    binaries += _b
    hiddenimports += _h

# collect_all also lists every google.auth / google.oauth2 submodule as a hidden
# import, and Analysis cannot resolve one of them (the distro `google` shadows
# the namespace, above), so each logged "ERROR: Hidden import ... not found" --
# dozens of false errors that would hide a real one (CL-0061). Drop exactly
# those names; the files still ship through `datas`.
hiddenimports = [
    _h for _h in hiddenimports
    if not _h.startswith(('google.auth.', 'google.oauth2.'))
    and _h not in ('google.auth', 'google.oauth2')
]

# Windows has no system tz database, so CPython's zoneinfo falls back to the
# `tzdata` package. Without it `available_timezones()` returns an empty set on
# the shipped .exe: the Settings timezone control renders with no options, every
# timezone save fails, and ZoneInfo() raises -- which app.py swallows, so every
# timestamp in the app degrades to a raw ISO string. requirements.txt installs it
# on Windows only (DESIGN.md §3); Linux and macOS take their zone data from the OS.
if sys.platform == 'win32':
    _d, _b, _h = collect_all('tzdata')
    datas += _d
    binaries += _b
    hiddenimports += _h

# From Python 3.15, `cryptography` on Windows needs python3t.dll, which Python
# keeps in a side folder PyInstaller 6.22.3 does not search. Without it the .exe
# builds and starts, but every Google sync page is a 500 (CL-0214). Remove this
# once a PyInstaller release includes the fix for its issue 9562.
if sys.platform == 'win32' and sys.version_info >= (3, 15):
    binaries.append((os.path.join(sys.base_prefix, 'abi3t-compat', 'python3t.dll'), '.'))

a = Analysis(
    [os.path.join(ROOT, 'launcher.py')],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=['pytest'],  # a test tool the app never uses: keep it out of the download
)
pyz = PYZ(a.pure)

if sys.platform.startswith('win'):
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name='Contact-List', console=False,
        icon=os.path.join(ROOT, 'packaging', 'icon.ico'),
    )
else:
    _icon_name = 'icon.icns' if sys.platform == 'darwin' else 'contact-list.png'
    _icon = os.path.join(ROOT, 'packaging', _icon_name)
    exe = EXE(
        pyz, a.scripts, [], exclude_binaries=True,
        name='Contact-List', console=False, icon=_icon,
    )
    coll = COLLECT(exe, a.binaries, a.datas, name='Contact-List')
    if sys.platform == 'darwin':
        app = BUNDLE(
            coll, name='Contact List.app',
            icon=os.path.join(ROOT, 'packaging', 'icon.icns'),
            bundle_identifier='com.contactlist.app',
        )
