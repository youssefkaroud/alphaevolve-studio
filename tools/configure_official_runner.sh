#!/usr/bin/env bash
# Clone the upstream AlphaEvolve checkout and point ALPHAEVOLVE_REPO at it.
#
# The official-runner gate asks for a checkout of google-deepmind/alphaevolve
# that is separate from this repository. This keeps one outside the repository,
# so that it is never committed, and writes the export line to
# ~/.config/alphaevolve-studio/env. That file holds a path and no secret.
#
#   tools/configure_official_runner.sh [CHECKOUT_DIR] [--bashrc]
#
# CHECKOUT_DIR defaults to $HOME/upstream/alphaevolve. With --bashrc a marked
# line that sources the env file is added to ~/.bashrc once, so that new
# interactive shells, and the local server started from one, see the variable.
set -euo pipefail

UPSTREAM_URL="https://github.com/google-deepmind/alphaevolve.git"
CHECKOUT=""
BASHRC=0
for argument in "$@"; do
  case "$argument" in
    --bashrc) BASHRC=1 ;;
    -h|--help)
      sed -n '2,20p' "${BASH_SOURCE[0]}" | sed -n '/^#/{s/^# \{0,1\}//;p;}'
      exit 0
      ;;
    -*)
      echo "Unknown option '$argument'." >&2
      exit 2
      ;;
    *)
      if [[ -n "$CHECKOUT" ]]; then
        echo "Only one checkout directory may be given." >&2
        exit 2
      fi
      CHECKOUT="$argument"
      ;;
  esac
done
CHECKOUT="${CHECKOUT:-${ALPHAEVOLVE_UPSTREAM_HOME:-$HOME/upstream}/alphaevolve}"
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
case "$CHECKOUT/" in
  "$REPO_ROOT"/*)
    echo "The checkout must be outside this repository ($REPO_ROOT); it would otherwise be committed." >&2
    exit 2
    ;;
esac
mkdir -p -- "$(dirname -- "$CHECKOUT")"
CHECKOUT="$(cd -- "$(dirname -- "$CHECKOUT")" && pwd)/$(basename -- "$CHECKOUT")"

if [[ -d "$CHECKOUT/.git" ]]; then
  if [[ -n "$(git -C "$CHECKOUT" status --porcelain)" ]]; then
    echo "The checkout has local changes; it is left as it is."
  else
    git -C "$CHECKOUT" fetch --quiet origin
    git -C "$CHECKOUT" merge --ff-only --quiet FETCH_HEAD ||
      echo "The checkout is not a fast-forward from origin; it is left where it is."
  fi
else
  git clone --quiet "$UPSTREAM_URL" "$CHECKOUT"
fi

if [[ ! -f "$CHECKOUT/src/run.py" ]]; then
  echo "$CHECKOUT does not contain src/run.py; it is not an AlphaEvolve checkout." >&2
  exit 1
fi

ENV_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/alphaevolve-studio"
ENV_FILE="$ENV_DIR/env"
MARKER="# alphaevolve-studio: official runner (tools/configure_official_runner.sh)"
mkdir -p -- "$ENV_DIR"
chmod 700 "$ENV_DIR"
printf 'export ALPHAEVOLVE_REPO=%q\n' "$CHECKOUT" > "$ENV_FILE"

if [[ "$BASHRC" == "1" ]]; then
  touch "$HOME/.bashrc"
  if ! grep -Fq "$MARKER" "$HOME/.bashrc"; then
    {
      printf '\n%s\n' "$MARKER"
      printf '[ -f %q ] && . %q\n' "$ENV_FILE" "$ENV_FILE"
    } >> "$HOME/.bashrc"
  fi
fi

echo "official-runner: ready"
echo "  checkout: $CHECKOUT ($(git -C "$CHECKOUT" rev-parse --short HEAD))"
echo "  env file: $ENV_FILE"
if [[ "$BASHRC" == "1" ]]; then
  echo "  ~/.bashrc sources the env file; a shell that is already open must run: . $ENV_FILE"
else
  echo "  to use it in this shell: . $ENV_FILE"
  echo "  to do that in every new shell: $0 --bashrc"
fi
