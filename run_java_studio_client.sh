#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
JAVAC_BIN="${JAVAC:-$(command -v javac || true)}"
JAVA_BIN="${JAVA:-$(command -v java || true)}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
if [[ -z "$JAVAC_BIN" || -z "$JAVA_BIN" ]]; then
  echo "A JDK (javac and java) is required." >&2
  exit 1
fi
BUILD_DIR="$HERE/build/studio-java-client"
# Keep provider or database credentials out of the standalone Java client process too.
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
mkdir -p "$BUILD_DIR"
"$JAVAC_BIN" -encoding UTF-8 --release 11 -d "$BUILD_DIR" \
  "$HERE/local_studio/clients/java/org/alphaevolve/studio/client/StudioApiClient.java" \
  "$HERE/local_studio/clients/java/org/alphaevolve/studio/client/StudioApiExample.java"
exec "$JAVA_BIN" -cp "$BUILD_DIR" org.alphaevolve.studio.client.StudioApiExample "$@"
