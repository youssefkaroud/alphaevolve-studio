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
mkdir -p "$BUILD_DIR"
"$JAVAC_BIN" -encoding UTF-8 --release 11 -d "$BUILD_DIR" \
  "$HERE/local_studio/clients/java/org/alphaevolve/studio/client/StudioApiClient.java" \
  "$HERE/local_studio/clients/java/org/alphaevolve/studio/client/StudioApiExample.java"
exec "$JAVA_BIN" -cp "$BUILD_DIR" org.alphaevolve.studio.client.StudioApiExample "$@"
