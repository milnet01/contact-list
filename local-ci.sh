#!/usr/bin/env bash
# Run GitHub's CI locally, before pushing. The checks are scripts/gate.sh and the
# dev-tool pins are requirements-dev.txt; ci.yml uses the same two files, so
# there is one list of steps (local-gate.md § 3). This script adds the matrix
# loop, and fails if its Python list differs from ci.yml's.
#
# By design:
#   - Each matrix Python runs in its own cached venv under .ci-venvs/ (a fresh,
#     isolated env like CI), separate from the project's ./venv used to run the app.
#
# Getting the matrix interpreters: a distro usually ships exactly one Python, so
# most of the matrix would otherwise be unrunnable here. `uv` fetches any CPython
# without root, which is what lets this script cover the whole matrix rather than
# just the system version. It is resolved in this order:
#   1. python<ver> on PATH (a distro or pyenv install)
#   2. `uv python find <ver>`  — already fetched
#   3. `uv python install <ver>` — fetch it now, once, then reuse
# If a version cannot be obtained at all, the run FAILS rather than passing with a
# warning: a green light that silently skipped a third of the matrix is worse than
# no green light, and that is exactly what shipped the 3.12/3.14 gap.
set -uo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1

# The working tree as `git add -A` would commit it, hashed through a throwaway
# index; the real index is not touched. Prints nothing outside a git repository.
worktree_hash() {
    local gitdir idx tree
    gitdir=$(git rev-parse --git-common-dir 2>/dev/null) || return 0
    idx=$(mktemp "$gitdir/ants-gate-index.XXXXXX") || return 0
    cp "$(git rev-parse --git-path index)" "$idx" 2>/dev/null
    if GIT_INDEX_FILE="$idx" git add -A . 2>/dev/null \
       && tree=$(GIT_INDEX_FILE="$idx" git write-tree 2>/dev/null); then
        echo "$tree"
    fi
    rm -f "$idx"
}

# Hashed before the checks, so the pass recorded at the end is for the tree
# that was tested (CL-0110).
tree_before=$(worktree_hash)

# The checks themselves are scripts/gate.sh, which ci.yml runs too; the dev-tool
# pins are requirements-dev.txt, which both install. What this script owns is
# the matrix loop, so it checks its list against ci.yml's below.
CI_PYTHONS="3.12 3.13 3.14 3.15"

VENV_ROOT="$APP_DIR/.ci-venvs"
failures=0
unobtainable=""

# The legs must be ci.yml's legs (local-gate.md § 3): a Python added there and
# not here would never run locally, and nothing else would say so.
wf_pythons=$(grep -oE 'python-version: \[[^]]*\]' .github/workflows/ci.yml | grep -oE '[0-9]+\.[0-9]+' | tr '\n' ' ')
if [ -z "$wf_pythons" ]; then
    echo "!!! ERROR: no one-line 'python-version: [...]' list in ci.yml, which this script needs."
    exit 1
fi
if [ "${wf_pythons% }" != "$CI_PYTHONS" ]; then
    echo "!!! ERROR: CI_PYTHONS ($CI_PYTHONS) != ci.yml's matrix (${wf_pythons% }). Make them agree."
    exit 1
fi

# uv installs to ~/.local/bin, which isn't always on a non-login shell's PATH.
export PATH="$HOME/.local/bin:$PATH"

resolve_python() {  # resolve_python <version> -> prints an interpreter path, or nothing
    local ver="$1" p
    if command -v "python${ver}" >/dev/null 2>&1; then
        command -v "python${ver}"; return 0
    fi
    command -v uv >/dev/null 2>&1 || return 1
    if p=$(uv python find "$ver" 2>/dev/null) && [ -x "$p" ]; then
        echo "$p"; return 0
    fi
    # Not present yet — fetch it once (a ~35 MB download), then re-resolve.
    echo "    fetching CPython ${ver} via uv (one-time)..." >&2
    uv python install "$ver" >&2 2>/dev/null || return 1
    p=$(uv python find "$ver" 2>/dev/null) && [ -x "$p" ] && { echo "$p"; return 0; }
    return 1
}

# Progress for the machine's job queue, where there is one ("5 of 12 tasks
# completed"). Nothing happens on a machine without the tool.
report_tasks() {  # report_tasks <total>|+1
    if command -v quiet-machine >/dev/null 2>&1; then quiet-machine tasks "$1"; fi
}

run_step() {  # run_step "<label>" <command...>
    local label="$1"; shift
    echo "=== $label ==="
    if "$@"; then
        echo "--- $label: PASS"
    else
        echo "--- $label: FAIL"
        failures=$((failures + 1))
    fi
    echo
}

# One matrix leg: refresh its venv, then run the checks; exits with its failure
# count. The legs run at once, so each has its own tool caches: mypy keys its
# cache by pyproject's python_version, which all legs share. PYTEST_ADDOPTS is
# replaced, not added to: an inherited "-k name" would run a few tests and still
# record a full pass (CL-0182).
run_leg() {  # run_leg <version> <interpreter>
    local ver="$1" py="$2" venv="$VENV_ROOT/py$1" cache="$VENV_ROOT/py$1-cache"
    local stamp want
    # Each leg runs in its own background shell, so this resets its copy only.
    failures=0
    echo "########## Python ${ver} ($("$py" --version 2>&1)) ##########"

    # CI builds a FRESH environment every run; reusing a venv here would drift
    # from that. Most importantly, a dependency REMOVED from requirements.txt
    # lingers in an existing venv — so the code still imports it locally and
    # fails in CI. Stamp the venv with what produced it and rebuild when that
    # changes, which keeps the common case fast without the stale-env class of
    # false pass.
    stamp="$venv/.ci-stamp"
    want="$("$py" -c 'import sys;print(sys.version)' 2>&1)|$(sha256sum requirements.txt requirements-dev.txt | cut -d' ' -f1 | tr '\n' ' ')"
    if [ -d "$venv" ] && [ "$(cat "$stamp" 2>/dev/null)" != "$want" ]; then
        echo "    inputs changed since this venv was built — rebuilding it"
        rm -rf "$venv"
    fi
    if [ ! -d "$venv" ]; then
        "$py" -m venv "$venv"
    fi
    # --upgrade on both, because requirements.txt pins MAJORS only and CI builds
    # a fresh environment every run -- so CI resolves to the newest in-range
    # release while a plain `pip install -r` into a cached venv reports
    # "already satisfied" and keeps the old one. The stamp below cannot catch
    # that: it hashes our inputs, and none of them changes when UPSTREAM
    # publishes flask 3.2.0 or ruff 0.16.5. Without this the cached venv drifts
    # behind CI silently, which is the stale-env false pass this venv-stamping
    # was written to close, and it hides the dependency drift DESIGN.md §3
    # requires be surfaced.
    if ! "$venv/bin/python" -m pip install --quiet --upgrade pip \
       || ! "$venv/bin/pip" install --quiet --upgrade -r requirements.txt \
       || ! "$venv/bin/pip" install --quiet --upgrade -r requirements-dev.txt; then
        # Setup ran outside run_step and so incremented nothing: an index outage
        # left the cached tools in place, every check ran against a stale
        # environment, and the run still printed "CI PASSED".
        echo "!!! ERROR: dependency install failed for Python ${ver} -- its checks did NOT run against the intended environment."
        echo
        return 1
    fi
    printf '%s' "$want" > "$stamp"
    report_tasks +1

    run_step "[$ver] Checks (scripts/gate.sh python)" env PATH="$venv/bin:$PATH" \
        MYPY_CACHE_DIR="$cache/mypy" RUFF_CACHE_DIR="$cache/ruff" \
        PYTEST_ADDOPTS="-o cache_dir=$cache/pytest" \
        scripts/gate.sh python
    return "$failures"
}

# Per Python: the install, then the four checks of scripts/gate.sh, which report
# themselves. Then the JavaScript install and its one check.
# shellcheck disable=SC2086  # one word per version
set -- $CI_PYTHONS
report_tasks $(($# * 5 + 2))

mkdir -p "$VENV_ROOT"
pids=""
# Neither Ctrl-C nor a closed terminal reaches a background leg or the tools it
# starts, so stop them here. Each leg leads a process group of its own (set -m below): signalling
# this script's group would also stop whatever started it (CL-0184).
stop_legs() {
    local p
    trap '' INT TERM HUP
    for p in $pids; do kill -TERM -- "-$p" 2>/dev/null; done
    exit 130
}
trap stop_legs INT TERM HUP
legs=""
for ver in $CI_PYTHONS; do
    if ! py=$(resolve_python "$ver"); then
        echo "!!! ERROR: cannot obtain Python ${ver} — CI's ${ver} job is NOT mirrored."
        echo "    Install uv (https://docs.astral.sh/uv/) so this script can fetch it,"
        echo "    or install python${ver} yourself."
        echo
        unobtainable="$unobtainable $ver"
        continue
    fi
    set -m
    run_leg "$ver" "$py" > "$VENV_ROOT/py$ver.log" 2>&1 < /dev/null &
    pids="$pids $!"
    set +m
    legs="$legs $ver"
done
# Print each leg's log in matrix order once it ends.
# shellcheck disable=SC2086  # one word per process id
set -- $pids
for ver in $legs; do
    wait "$1"
    rc=$?
    shift
    cat "$VENV_ROOT/py$ver.log"
    failures=$((failures + rc))
done

# Mirrors ci.yml's js-lint job (CL-0077). A missing Node is a failure, not a
# skip, for the same reason a missing matrix Python is.
if command -v npm >/dev/null 2>&1; then
    if npm ci --silent --no-audit --no-fund; then
        report_tasks +1
        run_step "Checks (scripts/gate.sh js)" scripts/gate.sh js
    else
        echo "!!! ERROR: npm ci failed -- the JavaScript lint did NOT run."
        failures=$((failures + 1))
    fi
else
    echo "!!! ERROR: npm not found -- CI's js-lint job is NOT mirrored. Install Node.js."
    failures=$((failures + 1))
fi

if [ "$failures" -ne 0 ]; then
    echo "CI FAILED: $failures step(s) failed — fix before pushing."
    exit 1
fi
if [ -n "$unobtainable" ]; then
    echo "CI INCOMPLETE: could not obtain Python(s):$unobtainable — those matrix jobs did"
    echo "NOT run, so this is not a mirror of CI. Treat as a failure, not a pass."
    exit 1
fi
echo "CI PASSED: all checks green across the full Python matrix ($CI_PYTHONS)."

# Record the exact tree that passed (local-gate.md § 7.1), so the pre-push hook
# need not run this again for it. Any change to any file, this script included,
# gives another hash. A file changed during the run means no one tree was
# tested from start to end, so nothing is recorded.
[ -n "$tree_before" ] || exit 0
if [ "$(worktree_hash)" != "$tree_before" ]; then
    echo "Not recording a pass: files changed during the run, so no one version was tested throughout."
    exit 0
fi
gitdir=$(git rev-parse --git-common-dir)
mkdir -p "$gitdir/ants-gate-passed" && : > "$gitdir/ants-gate-passed/$tree_before"
echo "Recorded a full pass for tree $tree_before."
