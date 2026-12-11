#!/usr/bin/env bash
# Waits for the "Deploy sites" GitHub Actions run (.github/workflows/pages.yml) on a pushed
# commit and prints one city's result: success, failure or unknown (gh missing or logged
# out, no run found, or still going after 15 minutes). Exit code 0 / 1 / 2 to match.
#
#   ./wait_for_pages_deploy.sh victoria <sha>
#   ./wait_for_pages_deploy.sh vancouver <sha>
set -uo pipefail

JOB="${1:?city job name: victoria or vancouver}"
SHA="${2:?commit sha}"
REPO="$(git -C "$(dirname "$0")" remote get-url origin | sed -E 's#(git@github.com:|https://github.com/)##; s#\.git$##')"

for _ in $(seq 1 60); do
  RUN="$(gh run list -R "$REPO" --workflow pages.yml --commit "$SHA" --json databaseId --jq '.[0].databaseId' 2>/dev/null || true)"
  if [[ -n "$RUN" && "$RUN" != "null" ]]; then
    STATE="$(gh run view "$RUN" -R "$REPO" --json jobs --jq ".jobs[] | select(.name == \"$JOB\") | \"\(.status) \(.conclusion)\"" 2>/dev/null || true)"
    case "$STATE" in
      "completed success") echo success; exit 0 ;;
      completed*) echo failure; exit 1 ;;
    esac
  fi
  sleep 15
done
echo unknown
exit 2
