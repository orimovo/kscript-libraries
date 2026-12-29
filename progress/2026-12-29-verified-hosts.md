# Reuse CLI test hosts between unrelated changes

Preflight can now retrieve package and desktop test hosts in addition to
the cost host. Main can use the same fallback after a Scurry miss. Only a
successful main push that compiled the host locally can populate this
layer. The job, attempt, receipt, GitHub artifact digest, tar members and
profile must match. Each host is retained three days. A later failed
publication no longer hides an older verified host on the same key.

The key covers the compiler build inputs, Cargo flags, host profile,
toolchain, SDK on Windows and macOS, runner image and architecture, and
the checkout and build recipes. The CLI alone moves between runs. All
application, package and cost workloads still run. The release programs
start from clean targets. Preflight never publishes a reusable main seed.

The previous lookup failed the newer-failed-run regression before the
fix. Run python3 -B on tests/test_pr_host.py, tests/test_pr_native.py,
tests/compilers.py and tests/cut_release.py. The last two need PyYAML.
All passed locally. Hosted timing and actual reuse still need two eligible
runs with matching inputs.
