#!/usr/bin/env bash
# Compile and start the local AlphaEvolve Studio web/API workbench (JDK + Python only).
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
JAVAC_BIN="${JAVAC:-$(command -v javac || true)}"
JAVA_BIN="${JAVA:-$(command -v java || true)}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
BUILD_DIR="$HERE/build/local-studio"

# The browser/API process must not inherit provider credentials from the shell.
unset GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS || true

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
