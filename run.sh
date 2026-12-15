#!/usr/bin/env bash
# Run shipkit without setting anything up by hand.
#
#   ./run.sh new demo --backend python        # scaffold (no LLM calls)
#   ./run.sh run "a todo app: ..."            # the pipeline (calls Claude, costs money)
#
# Every argument goes straight to `ship`. On first use (and whenever pyproject.toml
# changes) it creates .venv next to this script and installs shipkit into it.
# Projects are created in the directory you call it from, as with `ship` itself.
#
# Optional:  SHIPKIT_EXTRAS=gemini ./run.sh ...   also installs the Gemini reviewer.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
STAMP="$VENV/.shipkit-installed"
EXTRAS="${SHIPKIT_EXTRAS:-}"

find_python() {
  for py in python3.13 python3.12 python3.11 python3; do
    if command -v "$py" >/dev/null 2>&1 &&
       "$py" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      echo "$py"; return 0
    fi
  done
  return 1
}

# macOS can mark the editable-install .pth file hidden (seen in iCloud-synced folders),
# and Python 3.13+ then skips it: "No module named 'shipkit'". Clearing it is harmless.
unhide() { [[ "$(uname)" == "Darwin" ]] && chflags -R nohidden "$VENV" 2>/dev/null || true; }

needs_install() {
  [[ ! -x "$VENV/bin/ship" || ! -f "$STAMP" ]] && return 0
  [[ "$ROOT/pyproject.toml" -nt "$STAMP" ]] && return 0
  [[ "$(cat "$STAMP")" != "$EXTRAS" ]] && return 0
  return 1
}

if [[ ! -x "$VENV/bin/python" ]]; then
  PY="$(find_python)" || { echo "run.sh: needs Python 3.11 or newer on PATH" >&2; exit 1; }
  echo "run.sh: creating $VENV with $PY" >&2
  "$PY" -m venv "$VENV"
fi

if needs_install; then
  target="$ROOT"
  [[ -n "$EXTRAS" ]] && target="$ROOT[$EXTRAS]"
  echo "run.sh: installing shipkit${EXTRAS:+ [$EXTRAS]}" >&2
  "$VENV/bin/python" -m pip install -q --upgrade pip
  "$VENV/bin/python" -m pip install -q -e "$target"
  printf '%s' "$EXTRAS" > "$STAMP"
fi

unhide

if ! "$VENV/bin/python" -c 'import shipkit' 2>/dev/null; then
  echo "run.sh: shipkit is installed but Python can't import it." >&2
  echo "        See Troubleshooting in README.md, or delete $VENV and run again." >&2
  exit 1
fi

export SHIPKIT_LAUNCHER="$ROOT/run.sh"
exec "$VENV/bin/ship" "$@"
