# Deliver the tray icon everywhere, and stop opening the page by itself (CL-0057, CL-0060)

**Status:** accepted (2026-08-06) — `/cold-eyes` converged by cap after 3 loops,
2 independent cold lanes per loop, 60 findings verified and 60 closed (59 fixed,
1 escalated to the user as a design decision and answered: decision 6). No verified
finding remains. Ready to implement.
**Kind:** fix.
**Source:** ROADMAP CL-0057 (in-session finding, root cause corrected by the user
2026-08-06) and CL-0060 (user decision, 2026-08-06).

**Blocker for:** CL-0059 (a *visible* tray icon with working Open / Restart / Quit).

**Contents:** 1. Goal · 2. Problem · 3. Scope decisions · 4. Design
(4.1 `run.sh` · 4.2 `--ignore-installed` · 4.3 build pre-flight · 4.4 `launcher.py` ·
4.5 distro prerequisite · 4.6 release workflow) · 5. Invariants (INV-1…9) ·
6. Failure modes · 7. Tests · 8. Alternatives · 9. Out of scope · 10. Resource cost ·
11. What checks this · 12. Cross-doc impact · 13. Cold-eyes loop log

*Layman:* the icon near the clock will now appear whichever way you start the app,
and the app will stop throwing a browser tab at you on every launch — you open the
page when you want it, from that icon. The one exception is a desktop with no tray
at all, where the tab still opens, because otherwise there would be no way to reach
the app.

## 1. Goal

After this ships, starting Contact List any of the three supported ways — `./run.sh`
from source, an AppImage you built yourself with `packaging/build-linux.sh`, or a
downloaded release — puts a working tray icon in the system tray, and **no start
whose tray comes up opens a web browser**. (Two narrow exceptions, both below.)

The two host-Python paths (`./run.sh` and a local build) reach that state by
borrowing the host's GI/GTK stack, so they need the §4.5 distro packages; where
those are absent the app still runs, headless, exactly as it does today (INV-7). A
**downloaded release needs nothing installed** — it carries its own bundled stack
(§4.5).

The page is then reached deliberately, three ways: the tray icon's *Open Contact
List* menu item; an external process manager, which opens `http://127.0.0.1:<port>`
from its own UI using the URL the launcher prints on startup; or typing the address.

Two narrow cases still open a browser, and both are the app answering a question
rather than volunteering: launching a **second** copy while one is already running
(a person asking to see the app — INV-5), and a start whose **tray failed to
appear**, where there would otherwise be no way in at all (INV-8, decision 6). A
start whose tray works opens nothing, which is the change this spec exists to make.

## 2. Problem

Two independent defects that happen to meet at the same question — *how does the
user get to the page?*

### 2.1 The tray icon only exists in CI-built releases (CL-0057)

`tray.py::run_tray` is complete and shipped, and `launcher.py::main` calls it. What
is missing is the library stack underneath it. `pystray` resolves to its
`pystray._appindicator` backend — `launcher.py::main` *defaults* it there with
`os.environ.setdefault('PYSTRAY_BACKEND', 'appindicator')` before `tray` is
imported, which an explicit user `PYSTRAY_BACKEND` still overrides. That
default is applied **on Linux only**, under a `sys.platform` guard: pystray
honours the variable by importing `pystray._<name>` unconditionally and does not
fall back when a named backend fails, and `_appindicator` opens with `import
gi`, so an unguarded default broke the tray outright on Windows and macOS — the
two platforms §9 relies on picking a native backend for themselves. That backend
imports the `gi` module — PyGObject — which ships as a **distro package with no
binary wheel**: `pip install PyGObject` builds from source and needs
`libgirepository` development headers, `pkg-config` and a C compiler. (The symptom
is the familiar `ERROR: Could not build wheels for PyGObject`; see
https://github.com/gfduszynski/cm-rgb/issues/45 for a representative report — the
canonical statement is PyGObject's own installation docs, which the implementer
should cite in the README instead of that issue.) So the only practical route is
for the interpreter to see the system copy.

`pystray._appindicator` requires `Gtk 3.0`, then tries `AppIndicator3` **first** and
falls back to `AyatanaAppIndicator3` — an order §4.3's pre-flight must mirror
exactly, or it rejects a host on which the tray would have worked.

Exactly one place arranges that, and it is not a packaging script:
`.github/workflows/release.yml` apt-installs the GI/Ayatana stack and then builds
inside `python3 -m venv --system-site-packages build-venv`, exporting
`PYTHON=build-venv/bin/python`.

Neither non-CI path does:

1. **From source.** `run.sh` creates its venv with a bare `python3 -m venv`, so
   `gi` is invisible to it. `launcher.py::main`'s tray call raises `ImportError`,
   the graceful fallback in the same function (`2026-07-12-system-tray-icon.md`
   INV-3) logs *"system tray unavailable or failed"* at INFO, and the app serves
   headless with no icon. Confirmed on an unmodified tree.
2. **Local AppImage.** `packaging/build-linux.sh` contains no
   `--system-site-packages` at all; its interpreter search is
   `for c in ./venv/bin/python python3 python`, which finds the same gi-less
   `./venv` that `run.sh` built. The build **exits 0** while logging
   `ERROR: Hidden import 'gi.repository.DBus' not found`, and the resulting
   AppImage serves normally, registers no tray item, and writes the same
   `ImportError` to `~/.config/contact-list/contact-list.log`. Verified against a
   built artefact, not inferred.

The fallback is graceful by design, which is precisely why this went unnoticed for
two releases: nothing fails, an icon simply never appears.

### 2.2 The app opens a browser on every start (CL-0060)

`launcher.py::main` started a daemon thread running `launcher.py::_open_when_ready`,
which polled the loopback port and called `browser.open_url` as soon as it accepted a
connection. That happened on **every** start that bound — including one driven by an
external process manager, and including a start whose whole purpose was to sit in
the tray. The user's position (2026-08-06): *"I don't want the site automatically
opened. That is why I wanted the tray icon or LWSM to be able to open the page."*

This is the same complaint as §2.1 seen from the other side: the automatic tab is
standing in for a tray icon that never arrives. Fixing either alone leaves the app
worse — remove the tab before the icon works and there is no way in at all.

## 3. Scope decisions (agreed with the user)

| # | Decision | Who, when |
|---|---|---|
| 1 | Fix CL-0057 by making the interpreters that actually run and build the app gi-capable, and document the distro prerequisite — rather than declaring the tray release-build-only. **In practice that is `--system-site-packages` in `run.sh` (§4.1) plus a loud GI pre-flight in `packaging/build-linux.sh` (§4.3)**: the build script creates no venv of its own, so there is nothing there to pass the flag to; it inherits `run.sh`'s venv or an interpreter named by `$PYTHON`. | User, 2026-08-06, choosing over "declare the tray release-build-only"; mechanism refined by the author once §4.3 was written. |
| 2 | Do **not** make the graceful tray fallback (`2026-07-12-system-tray-icon.md` INV-3) louder. It stays an INFO log. | User, 2026-08-06, explicitly declining the "do both" option. |
| 3 | The **unconditional** startup auto-open is removed outright, not suppressed behind a flag. A start whose tray comes up opens nothing. (Decision 6 below adds the one exception, agreed later the same day.) | User, 2026-08-06. |
| 4 | The single-instance hand-off keeps opening the browser **when the port came from the default chain** (`CONTACT_LIST_PORT` → 5002): launching a second time while one is serving opens the page and exits 0. Where `PORT` named the port it still exits non-zero opening nothing, unchanged from CL-0056. *"I agree on 1, it should only allowed to have one instance running at a time."* | User, 2026-08-06. |
| 5 | The app's own pinned dependencies must still resolve to the venv, not to distro-managed copies. | Author, 2026-08-06 — see §4.2; §8 records the alternative. |
| 6 | **When the tray fails to come up, the browser opens after all** — the auto-open survives as a *fallback*, not as a startup behaviour. Where there is no icon to click, the alternative is an app the user cannot reach at all (§6). A tray deliberately skipped via `LWSM_MANAGED` is **not** a failure and opens nothing. | User, 2026-08-06, after the review surfaced the unreachable-app case. |

**A consequence worth stating, because it deletes work.** CL-0060's open problem was
*"if a managed start must not open a browser, it needs its own signal — not
`LWSM_MANAGED`, which is unauthenticated and trivially forged."* Decisions 3 and 6
together dissolve it. The managed path returns from `main` **before** the tray block
(`launcher.py::main`, unchanged), so it never reaches either the deleted startup open
or decision 6's fallback: a managed server opens nothing without anything having to
suppress it. **No new environment variable or flag is introduced**, and
`LWSM_MANAGED` gates only what is shown: the tray icon, and the page that decision
4's hand-off would open (CL-0179).
INV-9 locks that in, deliberately using a *failing* tray stub so the test proves the
managed branch returns early rather than merely passing through a working tray.

## 4. Design

### 4.1 `run.sh` — a gi-capable venv, and a one-time rebuild of the stale one

`include-system-site-packages` is fixed when a venv is created and cannot be
toggled afterwards; the existing `venv/pyvenv.cfg` in every current clone says
`false`. So the flag alone would only help fresh checkouts. `run.sh` detects the
stale setting and rebuilds once.

**This block replaces `run.sh`'s existing "Create venv if missing" block** (the
`if [ ! -d "$VENV_DIR" ]` that currently holds a bare `python3 -m venv`); it is not
added alongside it. The per-launch `pip install -r requirements.txt` on the line
below stays exactly as it is.

```bash
# The tray icon's appindicator backend imports `gi` (PyGObject), a distro package
# with no binary wheel — so the venv must be able to see the system one.
# Two ways an existing venv can be unusable, and neither is "the directory is
# missing": include-system-site-packages is fixed at creation so a venv predating
# this change can never gain it, and a venv whose base interpreter was removed by a
# distro upgrade still looks present while being unable to run at all.
if [ -d "$VENV_DIR" ] && {
       ! grep -q '^include-system-site-packages = true' "$VENV_DIR/pyvenv.cfg" 2>/dev/null ||
       ! "$VENV_DIR/bin/python" -c '' 2>/dev/null
   }; then
    rm -rf "$VENV_DIR.old"
    mv "$VENV_DIR" "$VENV_DIR.old"      # put back if the rebuild fails (CL-0180)
fi

# If "$VENV_DIR" is missing, build_venv makes it with --system-site-packages, then
# forces OUR pinned deps into it even where the distro already satisfies the
# range -- see §4.2. One-time cost; the per-launch sync below stays a no-op.
```

Both halves of the guard were executed before being written here. `"$VENV_DIR/bin/python" -c ''`
exits 0 on a healthy venv and non-zero on one whose `pyvenv.cfg` and `bin/python`
were repointed at an absent interpreter — the 3.13 → 3.14 case of §6.

**Harmless on macOS, where no GI stack is needed — but not inert.** `run.sh` is also
the from-source path on macOS, and `--system-site-packages` there exposes whatever
the system or Homebrew Python carries, reopening §4.2's shadowing question. The
`--ignore-installed` step closes it for the same reason it does on Linux. macOS
needs no GI stack at all (`pystray` selects a native backend), so the change buys
nothing there and costs nothing either. No macOS packaging change is in scope (§9).

### 4.2 Why `--ignore-installed` at creation

`--system-site-packages` makes pip treat distro packages as already installed. On
this openSUSE machine the system Python carries Flask 3.1.3 and Pillow 12.3.0 —
both named directly in `requirements.txt` — plus Jinja2 3.1.6 and Werkzeug 3.1.8,
which arrive transitively via Flask. All four satisfy what the resolver asks for, so
a plain `pip install -r requirements.txt` into such a venv **installs none of them**
and the app silently runs on distro-managed copies. Measured 2026-08-06: after
`pip install -r requirements.txt` into a `--system-site-packages` venv,
`ls <venv>/lib64/python3.13/site-packages` contained `pystray`, `phonenumbers` and
the Google stack but no `flask`, `PIL`, `jinja2` or `werkzeug`.

That is a real hazard on two counts: a distro upgrade could change app behaviour
with no repo change, and a locally built AppImage would bundle different libraries
than CI's, since CI's ubuntu runner has no system Flask to shadow with.

`--ignore-installed` at creation time fixes it without recurring cost. Measured on
the same venv afterwards:

```
flask  -> <venv>/lib64/python3.13/site-packages/flask/__init__.py
PIL    -> <venv>/lib64/python3.13/site-packages/PIL/__init__.py
gi     -> /usr/lib64/python3.13/site-packages/gi/__init__.py
```

(`lib64` is the real directory on this distro; `lib` is a symlink to it, so both
spellings resolve.) `gi` is still borrowed — it is not in `requirements.txt`, so
`--ignore-installed` never touches it — and a subsequent plain
`pip install -r requirements.txt` completed in 0.68 s as a no-op, preserving
`run.sh`'s per-launch budget.

**The known limit, stated rather than papered over.** `--ignore-installed` runs
only at venv creation, so a dependency **added to `requirements.txt` later** is
resolved by the ordinary per-launch `pip install`, which will borrow a
distro-supplied copy if one already satisfies it. The remedy is
`rm -rf venv && ./run.sh`, and INV-2's *breaks when* clause carries the case. Doing
it per-launch instead was rejected in §8 on cost.

**Nothing in §4.1 reaches CI.** `local-ci.sh` builds its own per-Python environments
under `.ci-venvs/`, explicitly "separate from the project's `./venv` used to run the
app", and the release workflow makes its own `build-venv`. Editing `run.sh` changes
neither.

**But the release workflow already has this exposure independently, and this spec
does not close it.** `release.yml` creates `build-venv` with `--system-site-packages`
and then runs `pip install -r requirements.txt pyinstaller` **without**
`--ignore-installed` — the exact combination §4.2 exists to warn about. It is benign
today only because `ubuntu-latest` carries no system Flask to shadow with, which is a
fact about one runner image rather than an invariant, in a project whose policy keeps
runner images on latest. Recorded as an **accepted risk with a named re-test
trigger**: whenever the runner image is bumped, re-check whether the release AppImage
still bundles the pinned Flask/Pillow rather than a distro copy. Adding
`--ignore-installed` there would close it outright and is the obvious follow-up, but
it is a release-pipeline change beyond this spec's two roadmap items (§9).

### 4.3 `packaging/build-linux.sh` — build under a gi-capable interpreter

The script's interpreter search (`PY="${PYTHON:-}"`, else the first of
`./venv/bin/python python3 python`) stays, and CI's `PYTHON=` export keeps
overriding it. What changes is that when the search lands on `./venv/bin/python`,
that venv is now gi-capable by §4.1. The script gains a pre-flight that fails loudly
rather than producing a tray-less AppImage that exits 0.

**Insertion point:** immediately after the `$PY` fallback loop closes and before the
`TOOLS=` block that begins the appimagetool/runtime downloads. That is the only
position satisfying both constraints — `$PY` must already be resolved, and the probe
must run before the script spends time on ~100 MB of downloads it would then throw
away.

```bash
# PyInstaller can only bundle what the BUILD interpreter can import. Without this
# the build "succeeds" while logging "Hidden import 'gi.repository.DBus' not found"
# and ships an AppImage with no tray icon (CL-0057).
# The probe MIRRORS every require_version() pystray actually makes (§4.3.1) — not
# just the indicator one. DBus is the typelib CL-0052 already shipped a fix for
# (commit 3c817fc), and it is the one the error message above names.
if [ -z "$PY" ]; then
  echo "error: no Python interpreter found (tried \$PYTHON, ./venv/bin/python, python3, python)." >&2
  exit 1
fi
if ! err=$("$PY" -c "import gi
for ns, ver in (('Gtk','3.0'), ('Gio','2.0'), ('DBus','1.0')): gi.require_version(ns, ver)
try: gi.require_version('AppIndicator3','0.1')
except ValueError: gi.require_version('AyatanaAppIndicator3','0.1')" 2>&1); then
  echo "error: $PY cannot load the GI typelibs pystray needs — the AppImage would have no tray icon." >&2
  echo "       ${err##*$'\n'}" >&2   # the interpreter's own last line, which NAMES the namespace
  echo "       Install the GI stack (see README), or point \$PYTHON at an interpreter that has it." >&2
  exit 1
fi
```

**Capture stderr, do not discard it.** INV-6 requires the failure to *name* the
missing typelib, and `2>/dev/null` throws away the one line that does. Taking the
interpreter's last stderr line gives exactly that, verified on 2026-08-06:
`ValueError: Namespace NoSuchTypelib not available` for a missing typelib, and
`ModuleNotFoundError: No module named 'gi'` where PyGObject is absent entirely. The
remedy line avoids naming `./run.sh` unconditionally, because `$PY` may have come
from `$PYTHON` or the system `python3` rather than from `./venv` (§6).

#### 4.3.1 The typelibs pystray requires — the authoritative list

Taken from the installed package, not from memory
(`grep -rn require_version venv/lib/python3.13/site-packages/pystray/`):

| Namespace | Version | Where pystray asks for it |
|---|---|---|
| `Gtk` | 3.0 | `_appindicator.py`, `_gtk.py`, `_util/gtk.py` |
| `Gio` | 2.0 | `_util/notify_dbus.py` |
| `DBus` | 1.0 | `_util/notify_dbus.py` |
| `AppIndicator3` **or** `AyatanaAppIndicator3` | 0.1 | `_appindicator.py` — Ayatana is the fallback |

`DBus` and `Gio` are easy to miss because they are reached through
`_util/notify_dbus.py` rather than the backend module, and missing `DBus` is
exactly what made the tray silently fall back to headless on KDE during CL-0052
(*"ValueError: Namespace DBus not available"*, fixed in commit `3c817fc` by adding
`gi.repository.DBus` to the PyInstaller hidden imports). A pre-flight that probes
only the indicator namespace would pass on a host that still cannot run the tray.

Executed before being written here: the full four-namespace probe exits 0 under a
`--system-site-packages` venv on this machine (resolving the indicator to
`AyatanaAppIndicator3`, `AppIndicator3` being absent), and non-zero under the
current gi-less `./venv`. `gi.require_version` alone is sufficient to catch a
missing typelib — it raises `ValueError: Namespace <X> not available` without any
`from gi.repository import`, which is why `import gi` on its own would not do
(INV-6's *breaks when*).

The empty-`$PY` guard matters because the search loop can end with `PY` unset on a
machine with no `python3` at all, where `"$PY" -c …` would otherwise fail with a
confusing "command not found" rather than the real cause.

This is the one place the design deliberately *stops being graceful*: a missing
icon at runtime is a degraded app, but a release artefact built without one is a
defect that ships. **It gates the release job too**, since the workflow runs this
same script — CI passes it because its `build-venv` is created with
`--system-site-packages` on a runner where the apt step installed the stack.

### 4.4 `launcher.py` — remove the startup auto-open

Delete `_open_when_ready` and the module constant `_OPEN_DEADLINE_S`, and delete the
`threading.Thread(target=_open_when_ready, …)` start in `main`. The `import time` at
module scope becomes orphaned — `time.monotonic` and `time.sleep` are used nowhere
else in the file — and is removed with it.

**The open moves into the tray-failure branch** (decision 6). One line, inside the
existing `except` that already handles a tray that could not start:

```python
    try:
        import tray
        tray.run_tray(server, port)  # blocks on the main thread until Quit
    except Exception:
        logging.info(
            'system tray unavailable or failed; running without an icon', exc_info=True
        )
        # No icon means no way in — open the page rather than leave a running
        # server the user cannot reach (decision 6). A tray skipped on purpose via
        # LWSM_MANAGED returns above and never reaches here.
        open_url(f'http://127.0.0.1:{port}')
        server_thread.join()
        return 0
```

**No polling is needed here, which is why `_open_when_ready` goes rather than
moves.** `make_server` binds the socket in its constructor — the existing comment in
`main` says so, and it is why a bind failure is caught there — so by the time
control reaches the tray branch the listener is already up and a browser's
connection waits in the accept backlog. The 15-second poll existed only because the
old call site ran concurrently with startup.

Two consequences worth stating, because they are what make this cheap:

- **Every browser-open in `main` is now on the main thread.** The hand-off open
  already was; this one is too. Nothing is left on a daemon thread, so the
  swallowed-assertion and race hazards that dogged the old design are gone, and the
  tests in §7 need neither a sleep nor a thread-safe recorder.
- **`LWSM_MANAGED=1` still opens nothing** — it returns from `main` before the tray
  block ever runs. §3's consequence paragraph owns the reasoning; INV-9 locks it.

Everything else in `main` is untouched, and three things are explicitly preserved:

- the already-serving hand-off, which keeps its `browser.open_url` call and its
  `PORT`-explicit failure branch (CL-0056);
- the `LWSM_MANAGED` tray gate;
- the graceful tray fallback (`2026-07-12-system-tray-icon.md` INV-3, restated here
  as INV-7), still INFO, still joining the server thread.

`browser.open_url` stays imported — the hand-off uses it. `tray.py` is not touched
at all; its *Open Contact List* item already calls `open_url`, and it becomes the
primary way to reach the page.

### 4.5 The distro prerequisite

Documented in README beside the run instructions, for the two distro families the
project has evidence for:

**This applies to the two paths that use the host's Python — `./run.sh` from source
and a locally built AppImage. A downloaded release needs none of it**: the CI build
bundles the GI/GTK stack into the AppImage, which `DESIGN.md` §3 states as the
reason pystray does not count against the C-extension ban ("its Linux appindicator
backend relies on a GI/GTK3 stack that is a **build-time bundling artifact carried
in the AppImage** (§15), not a declared dependency"). Getting this scope wrong in
the README would tell every release downloader to install packages they do not need.

Each namespace of §4.3.1 has to be satisfiable. On openSUSE, verified by resolving
each typelib to its owning package with `rpm -qf /usr/lib64/girepository-1.0/<NS>.typelib`:

| Namespace | openSUSE package |
|---|---|
| PyGObject itself | `python3XX-gobject` |
| `Gtk-3.0` | `typelib-1_0-Gtk-3_0` |
| `Gio-2.0` | `typelib-1_0-Gio-2_0` |
| `DBus-1.0` | `girepository-1_0` |
| `AyatanaAppIndicator3-0.1` | `typelib-1_0-AyatanaAppIndicator3-0_1` (+ `libayatana-appindicator3-1`) |

`python3XX-gobject` carries openSUSE's interpreter version in its name — today
`python313-gobject`; a machine on a newer system Python needs the matching one, so
the README wording must not hard-code the digits.

**Debian/Ubuntu: start from the list the release workflow already proves works** —
`python3-gi gir1.2-ayatanaappindicator3-0.1 libayatana-appindicator3-1
libgirepository-1.0-1 gir1.2-glib-2.0 libgtk-3-0` — but that list is **incomplete as
written**, and §4.6 explains why that now matters more than it used to. Two of the
four namespaces have no package naming them:

- `libgtk-3-0` is the shared **library**, not the `Gtk-3.0` **typelib** that
  `gi.require_version('Gtk','3.0')` reads. The typelib package is `gir1.2-gtk-3.0`.
- Nothing in the list owns `DBus-1.0` at all — on Debian that typelib ships in the
  freedesktop GI package (`gir1.2-freedesktop`).

CI works today only because the Ayatana GI package pulls both in transitively. That
is a working arrangement resting on someone else's dependency graph — the same shape
this spec refuses elsewhere — so both should be named explicitly.

**This row was not verified on a Debian machine.** Unlike the openSUSE table above,
which was resolved package-by-package with `rpm -qf`, it is inferred from
`release.yml` plus the transitive argument. The implementer should confirm the two
package names on Ubuntu (`dpkg -S /usr/lib/*/girepository-1.0/Gtk-3.0.typelib` and
the same for `DBus-1.0.typelib`) before either reaches the README or the workflow.

### 4.6 The release workflow must be updated in the same change

§4.3's pre-flight runs in CI too, because the release job invokes the same script.
That converts today's *implicit* transitive dependency into a **hard release-blocking
gate**: if a future `ubuntu-latest` image, or an Ayatana package revision, stops
pulling `Gtk-3.0.typelib` or `DBus-1.0.typelib` transitively, the release build
starts failing at the pre-flight instead of silently shipping a tray-less AppImage.

That is the intended behaviour — failing loudly is the whole point of §4.3 — but it
means the workflow's apt step must stop relying on the transitive pull. Verified
2026-08-06: `.github/workflows/release.yml`'s install step names
`gir1.2-ayatanaappindicator3-0.1 libayatana-appindicator3-1 libgirepository-1.0-1
gir1.2-glib-2.0 python3-gi libgtk-3-0` and **neither `gir1.2-gtk-3.0` nor a
freedesktop typelib package**. Add both there, in the same commit that adds the
pre-flight; otherwise this spec ships a gate whose only protection against a red
release is luck.

Absent these packages, §4.1 still works and the app still runs — it falls back to
headless exactly as today (INV-7). Only `build-linux.sh` treats their absence as
fatal, and only at build time.

## 5. Invariants

- **INV-1** — A venv created by `run.sh` can load **every** GI namespace pystray
  requires (§4.3.1), on a machine with the §4.5 packages installed.
  *Test:* the §4.3 probe run against the app venv —
  `./venv/bin/python -c "import gi
  for ns, ver in (('Gtk','3.0'), ('Gio','2.0'), ('DBus','1.0')): gi.require_version(ns, ver)
  try: gi.require_version('AppIndicator3','0.1')
  except ValueError: gi.require_version('AyatanaAppIndicator3','0.1')
  print('ok')"` → `ok`. (Not runnable until §4.1 lands; the identical probe against a
  hand-made `--system-site-packages` venv succeeded on 2026-08-06, resolving the
  indicator to `AyatanaAppIndicator3`.)
  *Breaks when:* the venv is created without `--system-site-packages`, or predates
  this change and the §4.1 rebuild guard fails to fire. **Testing `AyatanaAppIndicator3`
  alone would also break it on a host carrying only the older `AppIndicator3`
  typelib** — the same trap §4.3's probe avoids, which is why this clause mirrors
  that probe rather than naming one namespace.

- **INV-2** — The app's own runtime dependencies resolve inside the venv, not to
  the system Python, despite `--system-site-packages`.
  *Test:* `./venv/bin/python -c "import flask; print(flask.__file__)"` → a path
  under `./venv/`, not under `/usr/`.
  *Breaks when:* the venv is created without `--ignore-installed` on a distro whose
  system Python already satisfies a dependency — Flask and Pillow are named
  directly in `requirements.txt`, Jinja2 and Werkzeug arrive transitively, and all
  four are satisfied by the system Python on this machine today. **Also breaks for
  any dependency added to `requirements.txt` after the venv was built** — see §4.2,
  which owns that limit and its remedy.

- **INV-3** — `run.sh` rebuilds a venv that is unusable for either reason — its
  `pyvenv.cfg` lacks `include-system-site-packages = true`, or its base interpreter
  no longer runs — and the rebuilt venv then satisfies INV-1, so the next start does
  not rebuild it again. The old venv is kept as `venv.old` until the new one is
  ready. If the rebuild fails, the old one is put back and started, and the next
  start tries again (CL-0180).
  *Test:* `tests/test_launch_failures.py::TestRebuildingTheVenv`, with stand-ins for
  python3 and pip, covers success and failure. Two manual recipes cover real tools,
  one per branch — the invariant has two halves and a recipe for one proves nothing
  about the other.
  (a) marker branch: `sed -i 's/^include-system-site-packages = true/include-system-site-packages = false/' venv/pyvenv.cfg`, then `./run.sh`; the rebuild message appears, and a second `./run.sh` does not repeat it.
  (b) orphaned-interpreter branch: `ln -sf /usr/bin/python3.99 venv/bin/python`, then `./run.sh`; the same rebuild message appears.
  (Both edit the working venv on purpose; the same `./run.sh` restores it by rebuilding, so neither needs a cleanup step.)
  *Breaks when:* the guard tests for the venv directory only, so an existing
  gi-less venv is reused forever; or it tests `pyvenv.cfg` only, so a venv orphaned
  by a system-Python upgrade keeps its `true` marker and is never rebuilt (§6).

- **INV-4** — A server start whose **tray comes up** opens no browser. This is the
  headline behaviour change: the unconditional startup open is gone.
  *Test:* `tests/test_launcher_no_autoopen.py::test_start_with_working_tray_opens_no_browser` —
  stub `_port_is_serving` → `False`, `create_app`, `werkzeug.serving.make_server` →
  a fake handle, and `tray.run_tray` → a no-op (a tray that starts and is then
  quit). Record `launcher.open_url` into a list; assert `main()` returns 0 and the
  list is empty. (Not runnable until §4.4 lands.)
  *Breaks when:* an unconditional browser-open is reintroduced on the binding path —
  including one added "just for the frozen build" or behind a new environment
  variable.

  **`tray.run_tray` must be stubbed**, here and in INV-9's test. With §4.4's
  auto-open thread gone, `main()` falls through to `tray.run_tray(server, port)`,
  which blocks the calling thread until Quit — so on exactly the gi-capable machine
  §4.1 creates, an unstubbed test hangs instead of passing. Every existing sibling
  in `tests/test_packaging.py` stubs it for this reason.

- **INV-5** — The single-instance hand-off still opens the browser and exits 0 when
  the port came from the default chain and the start is not managed (INV-9 wins: a
  managed one says where the app runs and exits 0), and still exits non-zero opening nothing
  when `PORT` named it.
  *Test:* `python -m pytest tests/test_packaging.py::test_launcher_single_instance_opens_browser tests/test_port.py::test_busy_port_with_explicit_port_fails_without_a_browser -q`
  → `2 passed`.
  *Breaks when:* INV-4 is implemented by removing `open_url` from `main` wholesale
  rather than from the startup path only — the likeliest way to overshoot.

- **INV-6** — A local `bash packaging/build-linux.sh` either produces an AppImage
  whose tray works, or fails non-zero naming the missing import. It never exits 0
  with `Hidden import 'gi.repository.DBus' not found` in its output.
  *Test:* manual recipe — create a bare venv (`python3 -m venv /tmp/bare`), run
  `PYTHON=/tmp/bare/bin/python bash packaging/build-linux.sh` and confirm a non-zero
  exit naming the missing typelib; then run it under `./venv/bin/python` and confirm
  exit 0 with no `Hidden import` line. (A bare venv, not an interpreter flag —
  `build-linux.sh` invokes `"$PY" -m PyInstaller` quoted, so a flag embedded in
  `$PYTHON` would fail as command-not-found rather than as the gi-less case.)
  *Breaks when:* the pre-flight checks only `import gi` without a
  `gi.require_version(...)` — `gi` alone imports fine on a machine with PyGObject
  but no typelibs, which is exactly the half-installed state that produced a silent
  tray-less build; or it checks the indicator namespace only, in which case a host
  missing `DBus` or `Gio` passes the probe and **still** emits the
  `Hidden import 'gi.repository.DBus' not found` line this invariant forbids
  (§4.3.1); or it checks `AyatanaAppIndicator3` only, rejecting a host that carries
  the older `AppIndicator3` typelib pystray prefers (§2.1).

- **INV-7** — With the §4.5 packages absent, the app still starts and serves; it
  logs the tray failure at INFO and runs headless. The process does not crash and
  the exit code is 0. The INFO record **carries a traceback by design** —
  `launcher.py::main`'s fallback logs with `exc_info=True`, so from source the
  traceback reaches stderr and when frozen it reaches
  `~/.config/contact-list/contact-list.log`. That is diagnostic output, not a crash.
  *Test:* `python -m pytest tests/test_launcher_no_autoopen.py::test_tray_failure_opens_browser -q`
  → `1 passed`.
  *Breaks when:* the tray import is hoisted out of the `try` in `launcher.py::main`,
  or the pre-flight of §4.3 is copied into the runtime path — it belongs to the
  build only.

- **INV-8** — A server start whose **tray fails** does open the browser, so a
  running app is never unreachable (decision 6).
  *Test:* `tests/test_launcher_no_autoopen.py::test_tray_failure_opens_browser` —
  same stubs as INV-4 except `tray.run_tray` raises `ImportError`; assert `main()`
  returns 0 and the recorded URL is `http://127.0.0.1:<port>`.
  *Breaks when:* the open is placed before the `try` rather than inside the
  `except`, which would reintroduce the unconditional open INV-4 forbids; or the
  `except` returns before opening.

- **INV-9** — A start with `LWSM_MANAGED=1` opens no browser **whether or not a tray
  would have worked**, because a deliberately skipped tray is not a failed one.
  *Test:* `tests/test_launcher_no_autoopen.py::test_managed_start_opens_no_browser` —
  set `LWSM_MANAGED=1`, stub as INV-4 but make `tray.run_tray` raise; assert
  `main()` returns 0 and nothing was recorded. The raise proves the managed path
  returns before the tray block rather than merely passing through it.
  `tests/test_launch_failures.py::test_a_managed_start_on_a_busy_port_opens_no_browser`
  covers the hand-off (CL-0179).
  *Breaks when:* the fallback open is moved above the `LWSM_MANAGED` return, or the
  managed branch is rewritten to fall through to the tray block. Either turns a
  managed server into one that sprays a browser tab on every start — the outcome
  CL-0056 and CL-0060 both exist to prevent.

## 6. Failure modes

| Assumption | When it breaks | Behaviour |
|---|---|---|
| The system Python has `gi` + the typelib | Packages not installed | Tray import fails → INV-7 headless fallback, INFO log. App works, no icon. |
| The venv's base Python matches the system one | System Python upgrades 3.13 → 3.14 and the old interpreter is removed | The venv directory still exists and its `pyvenv.cfg` still says `include-system-site-packages = true`, so **neither the marker check nor the venv-missing branch fires**. §4.1's second guard — `"$VENV_DIR/bin/python" -c ''` — is what catches this: the orphaned interpreter fails to run, the venv is rebuilt, and `--system-site-packages` then points at the new version's site-packages. |
| A distro package shadows a pinned dep | Only if §4.2's `--ignore-installed` is skipped | INV-2 fails; the app runs on distro copies. This is the pre-fix behaviour, so it degrades to today rather than to broken. |
| The tray is the only way in | Tray fails on a desktop with no tray support at all (GNOME without an AppIndicator extension is the common case) | **The browser opens** (INV-8, decision 6). This is the case that made the fallback necessary: on a frozen windowed build `launcher.py::_emit` can write nothing — `packaging/contact-list.spec` sets `console=False`, and `_emit`'s own docstring notes such a build *can* have `sys.stdout`/`sys.stderr` as `None`, in which case it no-ops — so the `Listening on http://127.0.0.1:<port>` line may reach no one. Without the fallback the user would have no icon, no tab and no visible address: a running server that cannot be reached. |
| The user wants the page and the tray is fine | Any normal start | Nothing opens. The tray icon's *Open Contact List*, an external manager, or a second launch (INV-5) are the ways in. |
| A manager starts a frozen build | `LWSM_MANAGED=1` on an AppImage | No tray (by request), no browser (INV-9), and the `Listening on` line may reach no one (`console=False`). This is **not** the unreachable case above: the manager chose the port — it either set `PORT` or accepted the 5002 default — so it already knows the URL and owns the job of opening it. Nothing to add. |
| `build-linux.sh` runs where `./venv` was never built | Fresh clone, build before first run | Interpreter search falls through to the system `python3`, which on this machine passes §4.3's probe (it owns the typelibs) and then fails at `"$PY" -m PyInstaller` with `No module named PyInstaller` — the system Python has neither PyInstaller nor Flask. Passing the pre-flight is not the same as being able to build. Remedy: run `./run.sh` once first, or export `PYTHON=`. |

## 7. Tests

Two edits to the existing suite are mandatory, and only the first fails loudly.

**1. Remove the four `launcher._open_when_ready` monkeypatch sites** —
`tests/test_port.py` (1) and `tests/test_packaging.py` (3), counted with
`grep -o _open_when_ready tests/*.py | wc -l` → `4`. Left in place they raise
`AttributeError` from `monkeypatch.setattr`, so the omission fails loudly at test
time rather than passing silently.

**2. Stub `launcher.open_url` in every test that lets the tray block RAISE — this one
passes silently while launching a real browser.** Decision 6 puts a real `open_url`
call inside the `except`, so a test that drives `tray.run_tray` to raise without
stubbing `open_url` spawns an actual browser window on every suite run, while still
returning 0 and still passing. Nothing in the suite notices; it is caught by reading
the diff.

**The set at risk is "tests that reach the tray block", which is not the same as
"tests that mention `run_tray`."** Audited 2026-08-06 against the current suite:

| Test | Reaches the tray block? | Safe today? |
|---|---|---|
| `test_packaging.py::test_launcher_falls_back_to_headless_when_tray_fails` | yes — stubs `run_tray` to a `boom` that raises | **NO — needs the `open_url` stub added** |
| `test_packaging.py::test_launcher_uses_make_server_threaded_loopback` | yes — stubs `run_tray` to a no-op | yes, never raises |
| `test_port.py::test_lwsm_managed_skips_the_tray` | no — `LWSM_MANAGED=1` returns first | yes |
| `test_port.py::test_tray_runs_unless_lwsm_managed_is_1` | yes — stubs `run_tray` to a recorder | yes, never raises |

So exactly **one** existing test needs the new stub. Note that `test_port.py`'s
shared `_stub_startup` helper stubs `_port_is_serving`, `create_app`, `make_server`
and `_open_when_ready` but **not** `run_tray` — it is safe only because each caller
that reaches the tray block stubs `run_tray` itself. Once step 1 deletes the
`_open_when_ready` line from that helper, any *new* test using it without its own
`run_tray` stub will hang on a gi-capable machine. Adding a `run_tray` no-op and an
`open_url` recorder to `_stub_startup` itself is the cheaper long-term shape and is
recommended, though not required for the four tests above.

| Invariant | Test | Status |
|---|---|---|
| INV-4 | `tests/test_launcher_no_autoopen.py::test_start_with_working_tray_opens_no_browser` | new |
| INV-8 | `tests/test_launcher_no_autoopen.py::test_tray_failure_opens_browser` | new |
| INV-9 | `tests/test_launcher_no_autoopen.py::test_managed_start_opens_no_browser` | new |
| INV-5 | `tests/test_packaging.py::test_launcher_single_instance_opens_browser`, `tests/test_port.py::test_busy_port_with_explicit_port_fails_without_a_browser` | exists, must keep passing |
| INV-7 | `tests/test_packaging.py::test_launcher_falls_back_to_headless_when_tray_fails` | exists, must keep passing |

**The three new tests run entirely on the main thread**, which is what makes them ordinary
tests. Decision 6 put the surviving open inside the tray-failure `except`, so no
browser-open happens on a daemon thread any more. That removes two hazards the
poll-thread design carried: an assertion raised inside an `open_url` stub would have
been swallowed by `threading.excepthook` and the run would stay green (verified
2026-08-06 by raising in a daemon thread and watching the parent survive), and the
open raced `main()`'s return. Neither applies now. Record `open_url` into a list and
assert on it after `main()` returns; no sleep, no recorder locking.

**Seeing INV-4 fail against pre-fix code** is a one-time author step, and it is the
one place the old race still bites — the *pre-fix* code being raced is exactly the
daemon-thread design decision 6 deletes. Two things are needed:

- Stub `_port_is_serving` to return `False` first (the single-instance check) and
  `True` afterwards, so the pre-fix poll thread finds a listener and opens. With the
  sibling tests' constant `False`, pre-fix code never reaches `open_url` and the run
  is green for the wrong reason.
- **Wait for the recorder rather than asserting immediately** — poll it for up to a
  second after `main()` returns before concluding nothing was opened. Without that,
  the daemon thread may not have run yet and the red is intermittent, which would
  read as "the test does not detect the bug".

Record the red run's output in the commit message; a test that has only ever been
green is a test nobody has seen work. Neither point applies to the shipped test,
which has no thread to wait for.

New tests go inside `tests/conftest.py`'s existing protection — it sets
`QT_QPA_PLATFORM=offscreen` and `SECRET_KEY` via `os.environ.setdefault` before any
test module loads, because importing `config` with `SECRET_KEY` unset writes a real
secret into `~/.config/contact-list`.

Baseline before this change: `400 tests collected` (`pytest tests/ -q --collect-only`).

## 8. Alternatives considered (and rejected)

- **Declare the tray a release-build-only feature** and make the graceful fallback
  (`2026-07-12-system-tray-icon.md` INV-3, this spec's INV-7) say so out loud.
  Rejected by the user, 2026-08-06: it fixes the honesty of the message without
  fixing the feature, and leaves CL-0059 permanently unshippable from source.
- **`pip install PyGObject` into the isolated venv.** No binary wheel exists; it
  builds from source against `libgirepository` headers, needs a compiler, and would
  add a direct dependency against DESIGN.md §3's budget of <8. It also would not
  help: the GTK3 and AppIndicator *typelibs* are distro files regardless.
- **Symlink only `gi` into an otherwise-isolated venv.** Surgical, and it would keep
  INV-2 for free — but it is non-idiomatic, ABI-couples the venv to the exact system
  Python build, and diverges from what `release.yml` already does. Matching CI's
  mechanism is worth more than the elegance.
- **`--ignore-installed` on every launch** rather than at creation. It would close
  §4.2's later-added-dependency hole outright, but it reinstalls the full dependency
  tree on every single launch, defeating the idempotent per-launch sync `run.sh` is
  built around (measured: 0.68 s as a no-op today). Rejected on cost.
- **Suppress the auto-open only under an external manager.** This was CL-0060's
  original framing. Superseded by decision 3 — the user does not want it on any
  path, which is both simpler and avoids inventing the trustworthy signal
  `LWSM_MANAGED` could not be.

## 9. Out of scope

- Confirming a *visible* icon with working menu items on a stock desktop — that is
  CL-0059, which this unblocks.
- `tray.py`'s menu contents. Already shipped by CL-0052; not rebuilt.
- Windows and macOS packaging. Neither uses `gi`; `pystray` picks a native backend.
- Any change to `LWSM_MANAGED`'s meaning, or any new launch flag.
- CL-0058 — a stale citation of `2026-07-10-standalone-launchers-design.md` INV-6
  (the loopback-bind invariant) elsewhere in the docs. Unrelated to this spec's own
  INV-6, and not touched here.

## 10. Resource cost

No new runtime state and no new pip dependency — the DESIGN.md §3 budget is
untouched. Two costs, both one-time and both local:

1. **Rebuilding an existing `venv` once** — a full `pip install` of the dependency
   tree. Estimated at tens of seconds; not measured, because the figure depends on
   the pip cache state and nothing in this spec rests on it.
2. **The §4.5 distro packages — 2.5 MB installed**, measured on 2026-08-06 with
   `rpm -q --qf '%{SIZE}\n' typelib-1_0-AyatanaAppIndicator3-0_1 libayatana-appindicator3-1 libayatana-indicator3-7 libdbusmenu-glib4 libdbusmenu-gtk3-4 libayatana-ido3-0_4-0 ayatana-indicator3-7-common python313-gobject | awk '{s+=$1} END {printf "%.1f MB\n", s/1048576}'`.
   That is the Ayatana chain plus PyGObject; `typelib-1_0-Gtk-3_0`,
   `typelib-1_0-Gio-2_0` and `girepository-1_0` were already present on this machine
   and are not counted.

The per-launch `pip install` stays a no-op, measured at 0.68 s.

## 11. What checks this

| Invariant | What catches a breach |
|------|----------------------|
| INV-1 | **nothing automated** — needs the real distro packages and a real venv; manual clause in §5, and CL-0059's acceptance re-checks it |
| INV-2 | **nothing automated** — asserting an import path inside CI's own venv would pass vacuously where no system Flask exists to shadow; manual clause in §5 |
| INV-3 | `tests/test_launch_failures.py::TestRebuildingTheVenv`; a real rebuild is the manual recipe in §5 |
| INV-4 | `tests/test_launcher_no_autoopen.py::test_start_with_working_tray_opens_no_browser` |
| INV-5 | `tests/test_packaging.py::test_launcher_single_instance_opens_browser` + `tests/test_port.py::test_busy_port_with_explicit_port_fails_without_a_browser` |
| INV-6 | **nothing automated** — the AppImage build is not run in the test suite; the §4.3 pre-flight is itself the mechanical catcher at build time |
| INV-7 | `tests/test_launcher_no_autoopen.py::test_tray_failure_opens_browser` |
| INV-8 | `tests/test_launcher_no_autoopen.py::test_tray_failure_opens_browser` |
| INV-9 | `tests/test_launcher_no_autoopen.py::test_managed_start_opens_no_browser`, `tests/test_launch_failures.py::test_a_managed_start_on_a_busy_port_opens_no_browser` |

Of the `nothing` rows, INV-1 and INV-2 are
honest limits of a Python test suite over shell and distro state; INV-6
is converted from "silent wrong output" to "loud failure" by §4.3, which is the best
available rung short of building an AppImage in CI on every push.

INV-8 and INV-9 are the rows worth noticing: both cover behaviour that appears only
when something *else* has already gone wrong, which is exactly the kind of path that
rots unnoticed. Both are real unit tests rather than manual clauses, so a later
refactor that hoists the open out of the `except` — or above the `LWSM_MANAGED`
return — fails the suite instead of shipping.

## 12. Cross-doc impact

- **README** — four claims that the browser opens automatically (the intro line, the
  "opens in your browser automatically" paragraph, the `run.sh` description, and the
  `launcher.py` file-map entry) become wrong and are corrected; §4.5's prerequisite
  table is added beside the Python-version requirement.
- **CLAUDE.md** — **no change needed.** The *Verifying a launch by hand* bullet
  already says "to prove a path opens *no* browser, you need it recorded, not merely
  unobserved", which is exactly the check this change makes routine. Listed here so
  a later reader knows it was considered rather than missed.
- **`launcher.py` module docstring** — responsibility 4 currently reads "open the
  browser once the socket is up, and run the system-tray icon on the main thread".
  The browser clause goes.
- **`run.sh` comment** — "launcher.py owns the tray + browser-open; no separate
  xdg-open here (it would open the browser twice)". The ownership clause **stays
  true** (the hand-off open still lives in `launcher.py`); what dies is the
  parenthetical double-open rationale, since a fresh `./run.sh` no longer opens
  anything. Reword rather than delete.
- **`docs/specs/2026-07-10-standalone-launchers-design.md`** — INV-4's "the browser
  is opened only after the socket accepts a connection" sentence is superseded.
  Annotated in place, never renumbered.
- **`docs/specs/2026-07-12-system-tray-icon.md`** — §6.1 is scoped to the build
  machine only; a pointer here records that the run machine needs the same stack.
- **CHANGELOG** — `Fixed` (tray icon now appears on from-source and locally built
  installs, not only CI releases) and `Changed` (a start no longer opens a browser
  when the tray comes up; it still opens one if the tray fails, so the app is never
  unreachable). The `Changed` entry must carry the exception — a flat "no longer
  opens a browser" would read as a bug the first time a user on a tray-less desktop
  sees a tab.
- **`.github/workflows/release.yml`** — the apt install step gains `gir1.2-gtk-3.0`
  and the freedesktop typelib package, in the **same commit** as §4.3's pre-flight.
  §4.6 owns why: the pre-flight gates the release job, and the two typelibs it
  demands are currently pulled in only transitively. Skipping this is how the spec
  ships a red release.
- **ROADMAP** — CL-0057 and CL-0060 flip to shipped; CL-0059 loses its blocker.

## 13. Cold-eyes loop log

| Loop | Date | Lanes | CRIT | HIGH | MED | LOW | Outcome |
|------|------|-------|------|------|-----|-----|---------|
| 3 | 2026-08-06 | 2 | 1 | 3 | 5 | 8 | All 17 verified, 0 unverified, all fixed. **Converged by cap** (`--max-loops` 3). Dimensions: dim 2×4, dim 5×3, dim 7×3, dim 1×2, dim 6×2, dim 4×1, dim 10×1, dim 15×1. Origin split: ~12 fix collateral from loop 2's additions, ~5 draft defects — the sweep-harder signal, so this loop ended with consolidation (three-times-stated facts in §4.2/INV-2/§8 and §3/§4.4 reduced to one home plus pointers) rather than a fourth dispatch. The CRITICAL was self-inflicted and caught by executing the spec's own code: loop 2's probe redirected stderr to `/dev/null`, discarding the `ValueError: Namespace <X> not available` line INV-6 requires it to report — it now captures stderr and echoes the interpreter's last line (verified in both the missing-typelib and missing-PyGObject shapes). Also: decision 1 still promised `--system-site-packages` in `build-linux.sh`, which creates no venv (corrected to name the pre-flight); §4.3's gate applies to the release job, whose apt list names neither `gir1.2-gtk-3.0` nor a DBus typelib and works only transitively — now §4.6 plus a §12 assignment; `release.yml`'s own `--system-site-packages` build-venv lacks `--ignore-installed`, recorded as an accepted risk with a runner-image-bump re-test trigger; and §7 described the at-risk test set by the wrong predicate (audited into a four-row table, conclusion unchanged: exactly one test needs the new stub). |
| 2 | 2026-08-06 | 2 | 2 | 3 | 5 | 8 | All 18 verified, 0 unverified. 17 fixed; 1 surfaced to the user as a design decision and answered, becoming decision 6 + INV-8 + INV-9. Dimensions: dim 2×5, dim 4×4, dim 5×3, dim 10×3, dim 15×2, dim 7×1. Origin split: ~10 fix collateral from loop 1, ~8 draft defects. The decisive finding was **not a doc defect**: with the auto-open gone, a frozen windowed build whose tray fails has no icon, no tab and no visible URL (`_emit` writes nothing when `console=False`), i.e. an unreachable running app — the user chose to keep the open as a tray-failure fallback. That answer also removed the daemon thread entirely, dissolving loop 1's swallowed-assertion and race problems. Also corrected: §4.3's probe omitted `DBus`/`Gio` (the very typelibs CL-0052 shipped commit `3c817fc` for, and the one named in the error string INV-6 forbids), §1 applied the distro prerequisite to downloaded releases against `DESIGN.md` §3, INV-1 tested Ayatana-only while §4.3 accepted either indicator, and `test_launcher_falls_back_to_headless_when_tray_fails` would have launched a real browser on every suite run. Orchestrator error recorded: the loop-2 packet carried a stale 377-line count (the doc was 503), which both lanes flagged. |
| 1 | 2026-08-06 | 2 | 1 | 6 | 8 | 10 | All 25 verified, 0 unverified, all fixed. Dimensions: dim 2×6, dim 6×6, dim 4×4, dim 7×4, dim 5×2, dim 9×1, dim 10×1, dim 15×1. Two of the draft's own prescriptions were executed and found wrong: the §4.3 pre-flight checked `AyatanaAppIndicator3` only, but `pystray._appindicator` probes `AppIndicator3` first (would have failed a working host); and §4.1's rebuild guard missed a venv orphaned by a system-Python upgrade, which §6 wrongly called handled. Also corrected: an `INV-3`/`INV-6` label collision with borrowed invariants, INV-4's test contract omitting the `tray.run_tray` stub (would hang on exactly the machines this change creates), INV-4's pre-fix red run being vacuous, INV-7 claiming "no traceback" against `exc_info=True`, and a resource figure wrong by 6× (400 KB → measured 2.5 MB). |
| impl | 2026-12-22 | 0 | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0179 amendment to INV-5 (a managed hand-off opens nothing, as INV-9 says) and CL-0180 amendment to INV-3 (the old venv is kept until the new one is ready); §11 names their tests. |
| impl | 2026-12-22 | 0 | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0209 removed two repeated tests that §7 still lists as they stood on 2026-08-06: `test_launcher_falls_back_to_headless_when_tray_fails` (INV-7 now names INV-8's test, which makes the same checks) and `test_lwsm_managed_skips_the_tray` (INV-9's test covers it). |
