# Linux desktop build overlap

On a Linux cache miss, run Clippy and the desktop tests while Debian 12
builds the release in a separate target directory. Wait for both before
staging the executable. Keep the glibc check and existing Preflight modes.

Local checks passed with bash -n and shellcheck on tools/window_program.sh
and python3 -B on tests/test_list.py, tests/test_pr_native.py and
tests/cut_release.py. The fake Cargo tests exercise concurrent startup,
failure before staging, both Linux architectures and split modes.
Hosted timings and the actual Debian builds still need verification.
