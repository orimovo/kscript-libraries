# Intel desktop CI

The window producer skips its dependency cache on verified Intel restores. The GUI job can start as soon as both the compiler and window binary are ready. A separate required Intel job runs Clippy, the library, binary and view test harnesses and Cargo doctests in parallel with that work. A cache miss runs the full Cargo test command. The harnesses stay outside native release artifacts. Packaging, tagging and ci-ok still require every check.

Local verification on macOS ARM with Rust 1.95.0 exercised compile-desktop, pack, install and check-desktop using the Intel role and the local architecture. Clippy passed. The three restored harnesses passed 30, 4 and 47 tests, and Cargo ran the empty doctest suite. Hosted Intel timing remains to verify. The Python suites test_pr_native, test_pr_host, test_list and cut_release passed 69 checks, including forced failures of every test harness. Workflow lint passed.
