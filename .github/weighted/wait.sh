#!/usr/bin/env bash
set -euo pipefail
while (( SECONDS < 720 )); do
  names=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/artifacts?per_page=100" \
    --jq '.artifacts[] | select(.expired == false) | .name')
  if grep -Fxq "input-$GITHUB_RUN_ATTEMPT-host" <<< "$names" &&
     grep -Fxq "input-$GITHUB_RUN_ATTEMPT-native" <<< "$names" &&
     grep -Fxq "input-$GITHUB_RUN_ATTEMPT-catalog" <<< "$names"; then
    echo "Inputs ready after ${SECONDS}s"
    exit 0
  fi
  sleep 5
done
echo 'Incomplete inputs after 12 minutes' >&2
exit 1
