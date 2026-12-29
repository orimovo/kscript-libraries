# Build each source PR once

Scurry looks up the original PR head when a queue push runs. A temporary
PR under `mergify/merge-queue/` would build the queue commit instead.
The shared Preflight guard now excludes that prefix from discovery and
all six package groups. Ordinary same-repository drafts still prebuild.
The queue push still runs every test and rebuilds locally on a miss.

The new regression failed on discovery at bf94059 and passed after the
guard changed. Run `python3 -B tests/cut_release.py QueueTests` with
PyYAML and `actionlint .github/workflows/prebuild.yml`. Both passed.
The full cut_release, test_pr_host, test_pr_native, test_signed_native,
test_signed_source, compilers and test_upload_cleanup suites passed
locally, 138 cases in total.

The current matrix has 29 workers including 10 macOS jobs, plus discovery.
The next temporary queue PR should allocate zero Preflight runners.
Hosted timings and the next queue event remain to be checked.
