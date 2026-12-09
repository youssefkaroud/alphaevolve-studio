#!/usr/bin/env bash
# Set the repository description and topics from any machine, using curl.
#
# Needs no local clone and no `gh` CLI -- just bash and curl. Intended for the
# case where you are working in the GitHub web UI and want to apply the metadata
# without setting up a development environment.
#
# A token is required. Either kind works:
#   * Classic PAT        -> tick the "repo" scope
#   * Fine-grained PAT   -> Repository permissions -> Administration: Read and write
# Create one at https://github.com/settings/tokens
#
# Usage (paste as one line, or export the variables first):
#   GH_TOKEN=ghp_xxx REPO=youssefkaroud/alphaevolve-studio ./set_repo_metadata_curl.sh
#
# Safety notes:
#   * The token is read from the environment, never from argv, so it does not
#     land in your shell history or in `ps` output.
#   * Run `history -d` or clear your history afterwards if you type it inline.

set -euo pipefail

: "${GH_TOKEN:?set GH_TOKEN to a PAT with Administration write (see header)}"
repo="${REPO:-youssefkaroud/alphaevolve-studio}"

api="https://api.github.com/repos/$repo"

description="Local-first workbench for authoring, validating, and scoring AlphaEvolve-style optimization tasks: genetic/QUBO search, provenance ledger, advisory council, fail-closed execution gates, and OpenAPI + Spring sidecar."

topics_json='{"names":["alphaevolve","evolutionary-algorithms","qubo","quantum-inspired","genetic-algorithm","optimization","python","java","spring-boot","openapi","provenance","reproducible-research","ai-safety","fail-closed","llm","workbench","cli","sqlite","sandboxing","benchmark"]}'

# jq may not exist; fall back to python3, then to a plain escaped string.
json_escape() {
  python3 -c 'import json,sys; print(json.dumps(sys.stdin.read().rstrip("\n")))'
}

body="{\"description\": $(printf '%s' "$description" | json_escape)}"

echo "repo: $repo"
echo

echo "== 1/2 description =="
curl --silent --show-error --fail-with-body \
  -X PATCH "$api" \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $GH_TOKEN" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  -d "$body" \
  -o /tmp/gh_desc_resp.json
rc=$?
if [ "$rc" -ne 0 ]; then
  echo "FAILED to set description (curl exit $rc). Common causes:"
  echo "  * the token lacks Administration: Read and write"
  echo "  * the token is expired or for another account"
  grep -o '"message"[^,}]*' /tmp/gh_desc_resp.json 2>/dev/null || true
  exit 1
fi
python3 -c 'import json; print("ok:", json.load(open("/tmp/gh_desc_resp.json")).get("description"))'

echo
echo "== 2/2 topics =="
curl --silent --show-error --fail-with-body \
  -X PUT "$api/topics" \
  -H "Accept: application/vnd.github+json" \
  -H "Authorization: Bearer $GH_TOKEN" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  -d "$topics_json" \
  -o /tmp/gh_topics_resp.json
rc=$?
if [ "$rc" -ne 0 ]; then
  echo "FAILED to set topics (curl exit $rc)."
  grep -o '"message"[^,}]*' /tmp/gh_topics_resp.json 2>/dev/null || true
  exit 1
fi
python3 -c 'import json; print("ok:", ", ".join(json.load(open("/tmp/gh_topics_resp.json")).get("names", [])))'

echo
echo "done. Verify at https://github.com/$repo"
