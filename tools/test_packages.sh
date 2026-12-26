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
"$runner" -B tests/web.py "$cli"
"$runner" -B tests/http_policy.py "$cli"
"$runner" -B tests/error_answers.py "$cli"
"$runner" -B tests/http_answers.py "$cli"
"$runner" -B tests/http_requests.py "$cli"
"$runner" -B tests/socket_server.py "$cli"
"$runner" -B tests/middleware.py "$cli"
"$runner" -B tests/typed_input.py "$cli"
"$runner" -B tests/router.py "$cli"
"$runner" -B tests/website.py "$cli"
"$runner" -B tests/written_sql.py "$cli"
"$runner" -B tests/test_app.py "$cli"
"$runner" -B tests/test_calls.py "$cli"
"$runner" -B tests/failure_log.py "$cli"
"$runner" -B tests/reload.py "$cli"
"$runner" -B tests/i18n.py "$cli"
"$runner" -B tests/localized.py "$cli"
"$runner" -B examples/calendar/check.py "$cli"
"$runner" -B tests/clock.py "$cli"
"$runner" -B tests/timezone.py "$cli"
"$runner" -B tests/log.py "$cli"
"$runner" -B examples/codecs/check.py "$cli"
"$runner" -B examples/deploy/check.py "$cli"
"$runner" -B tests/graph.py "$cli"
"$runner" -B tests/mask.py "$cli"
"$runner" -B tests/collection_helpers.py "$cli"
"$runner" -B tests/math_functions.py "$cli"
"$runner" -B tests/xml.py "$cli"
"$runner" -B tests/window.py "$cli"
"$runner" -B tests/desktop_samples.py "$cli"
"$runner" -B tests/terminal.py "$cli"
"$runner" -B tests/console.py "$cli"
"$runner" -B tests/settings.py "$cli"
"$runner" -B tests/io_files.py "$cli"
"$runner" -B tests/app_folders.py "$cli"
"$runner" -B tests/process_run.py "$cli"
"$runner" -B tests/static_files.py "$cli"
"$runner" -B tests/file_answers.py "$cli"
"$runner" -B tests/file_uploads.py "$cli"
"$runner" -B tests/live.py "$cli"
"$runner" -B tests/providers.py "$cli"
"$runner" -B tests/docker.py "$cli"
"$runner" -B tests/latex.py "$cli"
"$runner" -B tests/documents.py "$cli"
"$runner" -B tests/office.py "$cli"
"$runner" -B tests/debug.py "$cli"
"$runner" -B tests/docs.py "$cli"
"$runner" -B tests/ide/grammar.py "$cli"
"$runner" -B tests/ide/check.py "$cli" --editor
"$runner" -B tests/test_list.py
"$runner" -B tests/test_library_examples.py
"$runner" -B tests/library_examples.py "$cli"
list_slowest
