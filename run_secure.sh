#!/usr/bin/env bash
# Hidden-key launcher for any AlphaEvolve task directory; Ctrl-C stops the run.
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ORIGINAL_ARGS=("$@")

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 TASK_DIR --repo /path/to/alphaevolve [--dry-run | --eval-only] [--request-context PATH [--compact-request-context]] [--budget 40] [--provider gemini|openai|generic-openai|anthropic|custom] [--model MODEL] [--base-url URL] [--api-key-env NAME] [--allow-paid-model-calls]" >&2
  exit 2
fi

DRY_RUN=0
EVAL_ONLY=0
ALLOW_PAID=0
PROVIDER=gemini
for ((i = 0; i < ${#ORIGINAL_ARGS[@]}; i++)); do
  case "${ORIGINAL_ARGS[$i]}" in
    --dry-run) DRY_RUN=1 ;;
    --eval-only) EVAL_ONLY=1 ;;
    --allow-paid-model-calls) ALLOW_PAID=1 ;;
    --provider)
      if (( i + 1 < ${#ORIGINAL_ARGS[@]} )); then
        PROVIDER="${ORIGINAL_ARGS[$((i + 1))]}"
      fi
      ;;
    --provider=*) PROVIDER="${ORIGINAL_ARGS[$i]#--provider=}" ;;
  esac
done
case "$PROVIDER" in
  gemini) KEY_ENV=GEMINI_API_KEY; KEY_LABEL="Gemini API key" ;;
  openai) KEY_ENV=OPENAI_API_KEY; KEY_LABEL="OpenAI API key" ;;
  anthropic) KEY_ENV=ANTHROPIC_API_KEY; KEY_LABEL="Anthropic API key" ;;
  generic-openai|custom) KEY_ENV=STUDIO_MODEL_API_KEY; KEY_LABEL="$PROVIDER model API key" ;;
  *)
    echo "Unknown --provider '$PROVIDER'; choose gemini, openai, generic-openai, anthropic, or custom." >&2
    exit 2
    ;;
esac
# An explicit --api-key-env NAME wins (name only; the value is read at runtime).
for ((i = 0; i < ${#ORIGINAL_ARGS[@]}; i++)); do
  case "${ORIGINAL_ARGS[$i]}" in
    --api-key-env)
      if (( i + 1 < ${#ORIGINAL_ARGS[@]} )); then
        KEY_ENV="${ORIGINAL_ARGS[$((i + 1))]}"
      fi
      ;;
    --api-key-env=*) KEY_ENV="${ORIGINAL_ARGS[$i]#--api-key-env=}" ;;
  esac
done
if [[ ! "$KEY_ENV" =~ ^[A-Z_][A-Z0-9_]{1,63}$ ]]; then
  echo "--api-key-env must be an environment variable name like OPENAI_API_KEY." >&2
  exit 2
fi

if [[ "$DRY_RUN" == "1" && "$EVAL_ONLY" == "1" ]]; then
  echo "--dry-run and --eval-only cannot be combined." >&2
  exit 2
fi

if [[ "$DRY_RUN" == "0" && "$EVAL_ONLY" == "0" && "$ALLOW_PAID" != "1" ]]; then
  echo "Refusing a live model run without --allow-paid-model-calls; this is not a spending cap." >&2
  exit 2
fi

# Docker access comes first. The readiness gate probes the daemon itself, and a
# user who is in the docker group but not in this session's groups has to
# re-enter through `sg docker` before that probe can succeed.
if [[ "$DRY_RUN" == "0" && "${AE_DOCKER_REEXEC:-0}" != "1" ]] && ! docker info >/dev/null 2>&1; then
  if command -v sg >/dev/null 2>&1 && getent group docker >/dev/null 2>&1; then
    export AE_DOCKER_REEXEC=1
    exec sg docker -c "$(printf '%q ' "$0" "${ORIGINAL_ARGS[@]}")"
  fi
  echo "Docker is not accessible. Start Docker and grant this user access to the docker group." >&2
  exit 1
fi

# Candidate execution is blocked until every readiness gate passes. Check
# before hidden-key IO.
if [[ "$DRY_RUN" == "0" ]]; then
  GATE_REPO="${ALPHAEVOLVE_REPO:-}"
  for ((i = 0; i < ${#ORIGINAL_ARGS[@]}; i++)); do
    case "${ORIGINAL_ARGS[$i]}" in
      --repo)
        if (( i + 1 < ${#ORIGINAL_ARGS[@]} )); then
          GATE_REPO="${ORIGINAL_ARGS[$((i + 1))]}"
        fi
        break
        ;;
      --repo=*)
        GATE_REPO="${ORIGINAL_ARGS[$i]#--repo=}"
        break
        ;;
    esac
  done
  READINESS_ARGS=(--require-ready)
  if [[ -n "$GATE_REPO" ]]; then
    READINESS_ARGS+=(--repo "$GATE_REPO")
  fi
  "${PYTHON_BIN:-python3}" "$HERE/evaluation_readiness.py" "${READINESS_ARGS[@]}"
fi

# Hidden-key prompt stays strictly after the Docker probe and the readiness gate.
if [[ "$DRY_RUN" == "0" && "$EVAL_ONLY" == "0" && -z "${!KEY_ENV:-}" ]]; then
  read -rsp "$KEY_LABEL (input hidden): " SECRET_INPUT
  echo
  printf -v "$KEY_ENV" '%s' "$SECRET_INPUT"
  export "$KEY_ENV"
  unset SECRET_INPUT
fi

cleanup() { unset "$KEY_ENV"; }
trap cleanup EXIT

PYTHON_BIN="${PYTHON_BIN:-python3}"
# The run stays in this terminal's process group so that Ctrl-C reaches it.
# A separate session (setsid) would keep it alive after the interrupt, and the
# wrapper would wait for a run it can no longer stop. stdin is /dev/null: the
# key was read above, and nothing else may be typed into a paid run.
"$PYTHON_BIN" "$HERE/run_task.py" "$@" </dev/null
