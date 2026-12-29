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

## Intel companion startup

On main run 52509671135 the services binary refused the disposable config
because a 022 umask leaves a normal text file at 0644. The fixture now
creates it at 0600 before writing. The check for one link and private
permissions in the actual service stays in force. The regression reproduced
0644 before the change. All 24 tests in tests/test_pr_native.py passed
afterwards. Real x64 startup remains a required gate.
