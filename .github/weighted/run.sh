#!/usr/bin/env bash
set -euo pipefail
export TRIAL_REPORT="$RUNNER_TEMP/tests.tsv"
if [[ "$MODE" == current ]]; then
  export KSCRIPT_TEST_PART="$SHARD"
else
  export TRIAL_WORKER="$SHARD" TRIAL_PLAN="$RUNNER_TEMP/plan.tsv"
fi
bash tools/test_services.sh toolchain/target/release/kscript target/native/kscript-services-linux-x64
