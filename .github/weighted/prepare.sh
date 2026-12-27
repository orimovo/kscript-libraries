#!/usr/bin/env bash
set -euo pipefail
python3 -B .github/weighted/plan.py plan > "$RUNNER_TEMP/plan.tsv"
pg_config --bindir
command -v redis-server || { sudo apt-get update -q; sudo apt-get install -y --no-install-recommends redis-server; }
docker info --format '{{.ServerVersion}}'
if [[ "$MODE" == warm ]] && grep -Fxq "$SHARD"$'\t''tests/real_images.py' "$RUNNER_TEMP/plan.tsv"; then
  # Pre-fetch the same immutable digests that the real container tests exercise.
  grep -Eo 'docker.io/[a-zA-Z0-9_./-]+@sha256:[0-9a-f]{64}' libraries/kscript-run/src/images.kscript |
    xargs -P 3 -n 1 docker pull --quiet
fi
