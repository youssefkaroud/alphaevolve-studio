#!/usr/bin/env bash
# Compile and start the local AlphaEvolve Studio web/API workbench (JDK + Python only).
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
JAVAC_BIN="${JAVAC:-$(command -v javac || true)}"
JAVA_BIN="${JAVA:-$(command -v java || true)}"
# Fall back to a JDK installed outside PATH (common in sandboxes/CI images) before giving up.
if [[ -z "$JAVAC_BIN" || -z "$JAVA_BIN" ]]; then
  for candidate in ${STUDIO_JDK_HOME:+"$STUDIO_JDK_HOME"} /tmp/jdk-full /usr/lib/jvm/* "${JAVA_HOME:-}"; do
    if [[ -n "$candidate" && -x "$candidate/bin/javac" && -x "$candidate/bin/java" ]]; then
      JAVAC_BIN="$candidate/bin/javac"
      JAVA_BIN="$candidate/bin/java"
      break
    fi
  done
fi
if [[ -z "${PYTHON_BIN:-}" ]]; then
  if [[ -x "$HERE/.venv/bin/python" ]]; then
    PYTHON_BIN="$HERE/.venv/bin/python"
  else
    PYTHON_BIN="python3"
  fi
fi
BUILD_DIR="$HERE/build/local-studio"

# The browser/API process must not inherit provider or database credentials.
# Names come from studio_aspects.credentials (single source), then are unset here.
if command -v "${PYTHON_BIN:-python3}" >/dev/null 2>&1 && [[ -f "$HERE/studio_aspects/credentials.py" ]]; then
  while IFS= read -r credential_name; do
    [[ -n "$credential_name" ]] && unset "$credential_name"
  done < <(PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}" "${PYTHON_BIN:-python3}" - <<'PY_SCRUB' 2>/dev/null || true
from studio_aspects.credentials import is_credential_env_name
import os
print("\n".join(name for name in os.environ if is_credential_env_name(name)))
PY_SCRUB
  )
else
  unset GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS OPENAI_API_KEY ANTHROPIC_API_KEY || true
fi

if [[ -z "$JAVAC_BIN" || -z "$JAVA_BIN" ]]; then
  echo "A JDK (javac and java) is required. Install JDK 11 or newer." >&2
  exit 1
fi
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python 3 is required for local task/catalog helpers: $PYTHON_BIN was not found." >&2
  exit 1
fi
"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else "Python 3.10 or newer is required.")'

mkdir -p "$BUILD_DIR"
"$JAVAC_BIN" -encoding UTF-8 --release 11 --add-modules jdk.httpserver \
  -d "$BUILD_DIR" \
  "$HERE/local_studio/src/main/java/org/alphaevolve/studio/local/JsonCodec.java" \
  "$HERE/local_studio/src/main/java/org/alphaevolve/studio/local/LocalStudioServer.java"

exec "$JAVA_BIN" --add-modules jdk.httpserver -cp "$BUILD_DIR" \
  org.alphaevolve.studio.local.LocalStudioServer \
  --root "$HERE" \
  --webroot "$HERE/local_studio/web" \
  --python "$PYTHON_BIN" \
  --host "${STUDIO_HOST:-127.0.0.1}" \
  --port "${STUDIO_PORT:-8765}"
