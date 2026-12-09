#!/usr/bin/env bash
# Set this repository's description and topics.
#
# Why this is a script and not just a command someone ran once: the description
# and topics are repository *metadata*, which the GitHub API only accepts with
# App permission ``Administration: write``. A GitHub App installation token
# scoped to contents/issues/pull-requests gets HTTP 403 "Resource not accessible
# by integration" on both endpoints below -- even when the underlying account is
# an admin on the repo. So the change has to be applied by a token that holds
# that permission (a classic PAT with ``repo`` scope, or a fine-grained token
# with "Administration" read/write), or by hand in the web UI.
#
# Usage:
#   GH_TOKEN=<admin-capable-token> .github/scripts/set_repo_metadata.sh
#
# Web UI equivalent:
#   Settings -> General -> Description, and the "Topics" gear next to About.

set -euo pipefail

repo="${REPO:-$(gh repo view --json nameWithOwner --jq .nameWithOwner)}"

description=$(
  cat <<'TEXT'
Local-first workbench for authoring, validating, and scoring AlphaEvolve-style optimization tasks: genetic/QUBO search, provenance ledger, advisory council, fail-closed execution gates, and OpenAPI + Spring sidecar.
TEXT
)

# GitHub allows up to 20 topics, lowercase, hyphen-separated, <= 50 chars each.
topics=(
  alphaevolve
  evolutionary-algorithms
  qubo
  quantum-inspired
  genetic-algorithm
  optimization
  python
  java
  spring-boot
  openapi
  provenance
  reproducible-research
  ai-safety
  fail-closed
  llm
  workbench
  cli
  sqlite
  sandboxing
  benchmark
)

echo "repo:        $repo"
echo "description: $description"
echo "topics:      ${#topics[@]} -> ${topics[*]}"
echo

echo "== setting description =="
gh api -X PATCH "repos/$repo" -f description="$description" --jq '"ok: \(.description)"'

echo "== setting topics =="
args=()
for topic in "${topics[@]}"; do
  args+=(-f "names[]=$topic")
done
gh api -X PUT "repos/$repo/topics" "${args[@]}" --jq '"ok: \(.names | join(", "))"'

echo
echo "== verify =="
gh api "repos/$repo" --jq '"description: \(.description)"'
gh api "repos/$repo/topics" --jq '"topics: \(.names | join(", "))"'
