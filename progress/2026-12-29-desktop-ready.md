# Prepare the application worker while the window binary builds

In Libraries run 52503583406 the Linux x64 toolkit and Debian release
competed on one runner for 229 seconds. The application worker waited
261 seconds. Windows ARM installed Mesa after receiving its executable.

The Linux application worker now runs the locked Clippy and Cargo tests
on the same Ubuntu image and pinned toolchain before installing GUI packages.
Its desktop debug cache is separate from the compiler and release targets.
All producers use --build-only, which now leaves Linux tests to this worker.
The ordinary branch command still checks and builds together. Debian linking,
glibc validation, same-run download, digest checks and publication are unchanged.
Linux and Windows prepare display packages before the artifact wait.
A missing MSYS2 installation fails that preparation.

Verified locally with python3.15 -B on tests/test_pr_native.py,
tests/test_pr_host.py, tests/cut_release.py and tests/test_list.py Windows.
The publisher digest tests passed with shasum -a 256 in place of macOS
sha256sum, which lacks --strict. Also checked bash -n, shellcheck,
actionlint and git diff --check. Hosted GUI tests and timings remain open.
