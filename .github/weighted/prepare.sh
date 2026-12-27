#!/usr/bin/env bash
set -euo pipefail
python3 -B .github/weighted/plan.py plan > "$RUNNER_TEMP/plan.tsv"
pg_config --bindir
# The normal service list installs Redis *after* testing images on 6379.
# Preload only on warm workers, leaving that port free for Redis and Valkey.
if [[ "$MODE" == warm ]] && ! command -v redis-server; then
  sudo apt-get update -q
  sudo apt-get install -y --no-install-recommends redis-server
  sudo systemctl stop redis-server.service
  python3 -B - <<'PYTHON'
import socket
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 6379))
PYTHON
fi
docker info --format '{{.ServerVersion}}'
if [[ "$MODE" == warm ]] && grep -Fxq "$SHARD"$'\t''tests/real_images.py' "$RUNNER_TEMP/plan.tsv"; then
  # Pre-fetch the same immutable digests that the real container tests exercise.
  grep -Eo 'docker.io/[a-zA-Z0-9_./-]+@sha256:[0-9a-f]{64}' libraries/kscript-run/src/images.kscript |
    xargs -P 3 -n 1 docker pull --quiet
fi
