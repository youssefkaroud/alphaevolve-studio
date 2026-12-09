#!/usr/bin/env bash
# Read a CI run's failure detail on networks that block GitHub's log host.
#
# GitHub serves raw job logs from Azure Blob Storage (*.blob.core.windows.net).
# Networks that allow api.github.com but not that host get nothing back from
# `gh run view --log` -- the API redirects and the transfer dies with a TLS or
# DNS error, which surfaces as "EOF" or an empty body, not a helpful message.
#
# Annotations, step summaries, and check-run conclusions are served by
# api.github.com, so they remain readable. This script uses those instead.
#
# Usage:
#   .github/scripts/ci_diagnose.sh              # latest run on this branch
#   .github/scripts/ci_diagnose.sh 48180237496 # a specific run
#
# Requires: gh (authenticated), and jq or gh's built-in --jq.

set -uo pipefail

repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
run_id=${1:-}

if [ -z "$run_id" ]; then
  branch=$(git rev-parse --abbrev-ref HEAD)
  run_id=$(gh run list --branch "$branch" --limit 1 --json databaseId --jq '.[0].databaseId')
fi

echo "repo: $repo"
echo "run:  https://github.com/$repo/actions/runs/$run_id"
gh api "repos/$repo/actions/runs/$run_id" \
  --jq '"\(.status) / \(.conclusion // "pending")  sha=\(.head_sha[0:7])"' || exit 1

echo
echo "== jobs =="
gh api "repos/$repo/actions/runs/$run_id/jobs" \
  --jq '.jobs[] | "\(.conclusion // .status)  \(.name)"'

echo
echo "== failed steps =="
gh api "repos/$repo/actions/runs/$run_id/jobs" --jq '.jobs[] | select(.conclusion=="failure") | .id' \
| while read -r job; do
    gh api "repos/$repo/actions/jobs/$job" \
      --jq '.steps[] | select(.conclusion=="failure") | "  job '"$job"' step \(.number): \(.name)"'
  done

echo
echo "== annotations (the readable channel) =="
gh api "repos/$repo/actions/runs/$run_id/jobs" --jq '.jobs[] | .id' \
| while read -r job; do
    gh api "repos/$repo/check-runs/$job/annotations" --jq '.[] | "[\(.annotation_level)] \(.message)"' 2>/dev/null \
      || echo "  (check-run $job not queryable)"
  done

cat <<'NOTE'

Note: raw job logs live on *.blob.core.windows.net, which some networks block.
If `gh run view --log` returns nothing, the annotations above are the fallback.
Failing steps publish their real output there via
.github/scripts/publish_failure_output.py.
NOTE
