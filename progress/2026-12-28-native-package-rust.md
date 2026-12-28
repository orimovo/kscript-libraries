# Package host setup and failure log checks

In run 52272847303 job 161653945272 Rust installed seven components while computing the key (18s). A Preflight miss led to a 183s CLI build. The native failure log check took 129s, already on a worker of its own.

The Windows, Linux and macOS package host jobs and their Preflight producers now install the selected compiler's native Rust toolchain before computing the fingerprint and restoring Cargo dependencies. Only these native jobs omit formatting, Clippy and cross-target components. Rustup still resolves non-version pins and older checkouts. Windows application checks keep the runner's original default compiler. The native failure log build overlaps VM and standalone checks using separate outputs and joins before changes to the project. All assertions still run.

Local checks passed with actionlint, 10 tests in tests/test_pr_host.py, 34 in tests/cut_release.py, and tests/failure_log.py on a current macOS ARM debug host with KSCRIPT_TEST_NO_OPT=1. Older local binaries rejected the newer HTTP adapter. Windows timing, release host compilation and the full CI gate need hosted verification.
