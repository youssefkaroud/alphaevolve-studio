#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
JAVAC_BIN="${JAVAC:-$(command -v javac || true)}"
JAVA_BIN="${JAVA:-$(command -v java || true)}"
if [[ -z "$JAVAC_BIN" || -z "$JAVA_BIN" ]]; then
  echo "A JDK (javac and java) is required." >&2
  exit 1
fi
BUILD_DIR="$HERE/build/studio-java-client"
# Keep provider credentials out of the standalone Java client process too.
unset GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS || true
mkdir -p "$BUILD_DIR"
"$JAVAC_BIN" -encoding UTF-8 --release 11 -d "$BUILD_DIR" \
  "$HERE/local_studio/clients/java/org/alphaevolve/studio/client/StudioApiClient.java" \
  "$HERE/local_studio/clients/java/org/alphaevolve/studio/client/StudioApiExample.java"
exec "$JAVA_BIN" -cp "$BUILD_DIR" org.alphaevolve.studio.client.StudioApiExample "$@"
