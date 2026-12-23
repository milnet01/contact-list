"""Open the user's web browser, safely from a frozen (PyInstaller) build.

A frozen build runs with the PyInstaller bundle dir on LD_LIBRARY_PATH so the app
finds its own bundled libraries. But opening the browser shells out to a SYSTEM
program (xdg-open -> /bin/sh), which must NOT inherit that path or it loads our
bundled libs (e.g. an Ubuntu-built libreadline) and dies with a symbol-lookup
error on a host with a different libreadline. So on a frozen Linux build we spawn
the opener with the pre-bundle environment restored. PyInstaller saves the
original value in LD_LIBRARY_PATH_ORIG.
"""
from __future__ import annotations

import os
import subprocess
import sys
import webbrowser


def _system_env() -> dict[str, str]:
    """A copy of the environment without the PyInstaller bundle, so a spawned
    SYSTEM program loads the host's libraries. The bundle's own GTK sets more
    variables that point into it, and an AppImage's folder is gone once the app
    quits, while the browser it started runs on (CL-0345).

    Not only for xdg-open: server_control.py builds the restart child's
    environment from it too, so a change here changes restarts."""
    env = dict(os.environ)
    orig = env.pop('LD_LIBRARY_PATH_ORIG', None)
    if orig is None:
        env.pop('LD_LIBRARY_PATH', None)
    else:
        env['LD_LIBRARY_PATH'] = orig
    bundle = getattr(sys, '_MEIPASS', None)
    if bundle:
        for name, value in list(env.items()):
            parts = value.split(os.pathsep)
            kept = [p for p in parts if p != bundle and not p.startswith(bundle + os.sep)]
            if not kept:
                del env[name]
            elif kept != parts:
                env[name] = os.pathsep.join(kept)
    return env


def open_url(url: str) -> None:
    """Open ``url`` in the user's browser. On a frozen Linux build, spawn xdg-open
    with the host's library path (see module docstring); everywhere else use the
    stdlib webbrowser, which has no such leak."""
    if getattr(sys, 'frozen', False) and sys.platform.startswith('linux'):
        try:
            subprocess.Popen(
                ['xdg-open', url], env=_system_env(),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass  # xdg-open missing: fall through to webbrowser as a last resort
    webbrowser.open(url)
