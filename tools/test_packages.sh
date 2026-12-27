#!/usr/bin/env bash
# Every package check on the VM and in standalone programs, on any system.
# Needs KSCRIPT_CATALOG and RUNNER_OS. libraries.yml and branch.yml run it.
#   bash tools/test_packages.sh toolchain/target/release/kscript
set -euo pipefail
source tools/test_list.sh
runner=python3
cli=$1
if [[ "$RUNNER_OS" == Windows ]]; then
  runner=python
  cli=$cli.exe
fi

sites=(tests/failure_log.py tests/web.py tests/http_policy.py tests/error_answers.py tests/http_answers.py
  tests/http_requests.py tests/socket_server.py tests/middleware.py tests/typed_input.py
  tests/router.py tests/website.py tests/written_sql.py tests/test_app.py tests/test_calls.py)
reload=tests/reload.py
basic=(tests/i18n.py tests/localized.py examples/calendar/check.py tests/clock.py tests/timezone.py
  tests/log.py examples/codecs/check.py examples/deploy/check.py tests/graph.py tests/mask.py
  tests/collection_helpers.py tests/math_functions.py tests/xml.py tests/window.py tests/desktop_samples.py
  tests/terminal.py tests/console.py tests/settings.py)
static=tests/static_files.py
folders=(tests/io_files.py tests/app_folders.py tests/process_run.py)
answers=(tests/file_answers.py tests/file_uploads.py)
documents=(tests/documents.py tests/live.py tests/providers.py tests/docker.py tests/latex.py)
manuals=(tests/docs.py tests/office.py tests/debug.py)

checks() {
  local script
  for script in "$@"; do "$runner" -B "$script" "$cli" || return $?; done
}

if [[ ( "$RUNNER_OS" == Windows || "$RUNNER_OS" == Linux ) && -z "${ECOSYSTEM_OUTPUT:-}${KSCRIPT_TEST_PART:-}" ]]; then
  # Four independent groups on one runner. Each has its own temporary
  # projects, config and loopback ports. The native build in failure_log
  # takes about as long as all the other sites and basic checks together.
  web_checks() { list_packages "$cli" "${sites[@]}" "${basic[@]}"; }
  transfers() { checks "$reload" "$static" "${answers[@]}"; }
  local_files() { checks "${folders[@]}" "${documents[@]}" "${manuals[@]}"; }
  file_checks() { list_together transfers local_files; }
  list_together web_checks file_checks
else
  # Preserve the recorder's serial order and the existing pairs elsewhere.
  list_packages "$cli" "${sites[@]}"
  checks "$reload" "${basic[@]}"
  list_packages "$cli" "$static" "${folders[@]}"
  checks "${answers[@]}"
  list_packages "$cli" "${documents[@]}"
  list_packages "$cli" "${manuals[@]}"
fi
"$runner" -B tests/ide/grammar.py "$cli"
"$runner" -B tests/ide/check.py "$cli" --editor
"$runner" -B tests/test_list.py
"$runner" -B tests/test_library_examples.py
"$runner" -B tests/library_examples.py "$cli"
list_slowest
