#!/usr/bin/env bash
# Hidden-key, detached launcher for any AlphaEvolve task directory.
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ORIGINAL_ARGS=("$@")

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 TASK_DIR --repo /path/to/alphaevolve [--dry-run | --eval-only] [--request-context PATH [--compact-request-context]] [--budget 40] [--model MODEL] [--allow-paid-model-calls]" >&2
  exit 2
fi

DRY_RUN=0
EVAL_ONLY=0
ALLOW_PAID=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --eval-only) EVAL_ONLY=1 ;;
    --allow-paid-model-calls) ALLOW_PAID=1 ;;
  esac
done

if [[ "$DRY_RUN" == "1" && "$EVAL_ONLY" == "1" ]]; then
  echo "--dry-run and --eval-only cannot be combined." >&2
  exit 2
fi

if [[ "$DRY_RUN" == "0" && "$EVAL_ONLY" == "0" && "$ALLOW_PAID" != "1" ]]; then
  echo "Refusing a live model run without --allow-paid-model-calls; this is not a spending cap." >&2
  exit 2
fi

# Candidate execution is separately blocked until independent scoring and
# adversarial isolation gates pass. Check before Docker probes or hidden-key IO.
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

if [[ "$DRY_RUN" == "0" && "${AE_DOCKER_REEXEC:-0}" != "1" ]] && ! docker info >/dev/null 2>&1; then
  if command -v sg >/dev/null 2>&1 && getent group docker >/dev/null 2>&1; then
    export AE_DOCKER_REEXEC=1
    exec sg docker -c "$(printf '%q ' "$0" "${ORIGINAL_ARGS[@]}")"
  fi
  echo "Docker is not accessible. Start Docker and grant this user access to the docker group." >&2
  exit 1
fi

if [[ "$DRY_RUN" == "0" && "$EVAL_ONLY" == "0" && -z "${GEMINI_API_KEY:-}" ]]; then
  read -rsp "Gemini API key (input hidden): " GEMINI_API_KEY
  echo
  export GEMINI_API_KEY
fi

cleanup() { unset GEMINI_API_KEY; }
trap cleanup EXIT

PYTHON_BIN="${PYTHON_BIN:-python3}"
setsid "$PYTHON_BIN" "$HERE/run_task.py" "$@" </dev/null
