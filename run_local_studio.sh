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
HOST="${STUDIO_HOST:-127.0.0.1}"
PORT="${STUDIO_PORT:-8765}"
OPEN_MODE="auto"
for argument in "$@"; do
  case "$argument" in
    --open) OPEN_MODE="always" ;;
    --no-open) OPEN_MODE="never" ;;
    -h|--help)
      cat <<'USAGE'
Usage: ./run_local_studio.sh [--open | --no-open]

Starts the web workbench on STUDIO_HOST:STUDIO_PORT (127.0.0.1:8765 by
default). A browser is opened when one would show up on this machine: the
Windows browser on WSL, the desktop browser elsewhere, and none over SSH or
without a display, where the server prints its address.

  --open      open a browser even over SSH or without a display
  --no-open   start the server without opening a browser
USAGE
      exit 0
      ;;
    *)
      echo "Unknown option: $argument (try --help)" >&2
      exit 2
      ;;
  esac
done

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
  # No Python to ask: apply studio_aspects/credentials.py's names and suffixes by hand.
  for credential_name in \
    GEMINI_API_KEY GOOGLE_API_KEY OPENAI_API_KEY ANTHROPIC_API_KEY MISTRAL_API_KEY \
    GROQ_API_KEY DEEPSEEK_API_KEY COHERE_API_KEY OPENROUTER_API_KEY TOGETHER_API_KEY \
    FIREWORKS_API_KEY XAI_API_KEY PERPLEXITY_API_KEY CEREBRAS_API_KEY SAMBANOVA_API_KEY \
    AZURE_OPENAI_API_KEY HUGGINGFACEHUB_API_TOKEN STUDIO_MODEL_API_KEY \
    GOOGLE_APPLICATION_CREDENTIALS HF_TOKEN CO_API_KEY AWS_BEARER_TOKEN_BEDROCK \
    SUPABASE_ANON_KEY SUPABASE_SERVICE_ROLE_KEY SPRING_DATASOURCE_PASSWORD \
    SCORE_DATASOURCE_PASSWORD; do
    unset "$credential_name"
  done
  while IFS= read -r credential_name; do
    case "$credential_name" in
      *_API_KEY | *_API_TOKEN | *_ACCESS_TOKEN | *_AUTH_TOKEN | *_CLIENT_SECRET | *_SECRET_KEY | \
        *_PRIVATE_KEY | *_SERVICE_ROLE_KEY | *_DATASOURCE_PASSWORD)
        unset "$credential_name"
        ;;
    esac
  done < <(compgen -e)
fi

if [[ -z "$JAVAC_BIN" || -z "$JAVA_BIN" ]]; then
  echo "A JDK (javac and java) is required. Install JDK 11 or newer." >&2
  exit 1
fi
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python 3 is required for local task/catalog helpers: $PYTHON_BIN was not found." >&2
  exit 1
fi
"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else "Python 3.11 or newer is required.")'

mkdir -p "$BUILD_DIR"
"$JAVAC_BIN" -encoding UTF-8 --release 11 --add-modules jdk.httpserver \
  -d "$BUILD_DIR" \
  "$HERE/local_studio/src/main/java/org/alphaevolve/studio/local/JsonCodec.java" \
  "$HERE/local_studio/src/main/java/org/alphaevolve/studio/local/LocalStudioServer.java"

# The Python helpers read tasks, templates and evidence from this checkout,
# whatever directory the server was started from.
export ALPHAEVOLVE_STUDIO_ROOT="$HERE"

# Open the workbench once the server listens. A bind-all host is reached on
# loopback. The helper exits by itself when no browser would show up here, and
# after its timeout when the server never came up.
if [[ "$OPEN_MODE" != "never" ]]; then
  BROWSER_HOST="$HOST"
  case "$HOST" in
    0.0.0.0) BROWSER_HOST="127.0.0.1" ;;
    ::|"[::]") BROWSER_HOST="::1" ;;
  esac
  if [[ "$BROWSER_HOST" == *:* ]]; then
    BROWSER_URL="http://[$BROWSER_HOST]:$PORT/"
  else
    BROWSER_URL="http://$BROWSER_HOST:$PORT/"
  fi
  OPENER=(--wait-for "$BROWSER_HOST:$PORT" --timeout 30 "$BROWSER_URL")
  if [[ "$OPEN_MODE" == "always" ]]; then
    OPENER=(--open "${OPENER[@]}")
  fi
  PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}" "$PYTHON_BIN" "$HERE/studio_platform.py" "${OPENER[@]}" &
fi

exec "$JAVA_BIN" --add-modules jdk.httpserver -cp "$BUILD_DIR" \
  org.alphaevolve.studio.local.LocalStudioServer \
  --root "$HERE" \
  --webroot "$HERE/local_studio/web" \
  --python "$PYTHON_BIN" \
  --host "$HOST" \
  --port "$PORT"
