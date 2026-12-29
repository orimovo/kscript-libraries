# Reusing unchanged native programs from a signed main catalogue

The main-only lookup in tools/signed_source.py uses the independently pinned
verifier with the publisher public key and a temporary verification state.
The registry index authenticates all service and registry hashes. The verified
catalogue authenticates the desktop hashes. No private key is needed.

For each target, tools/signed_native.py checks the previous main workflow
attempt, exact hosted job, successful identity step, unique receipt, build
inputs and the actual bytes. The Linux glibc, Intel ABI and native execution
checks run on the current files, including on hits. The publisher requires all
the same jobs and verifies this run's hashes before signing. A miss builds
from clean targets. PR bundles and Cargo target caches remain excluded from
shipping binaries.

Run python3 -B on tests/test_signed_source.py, tests/test_signed_native.py,
tests/cut_release.py, tests/test_pr_native.py, tests/test_pr_host.py,
tests/test_package_schedule.py and tests/compilers.py. All seven local suites
passed. The first successful main push records identities. Compare its
producer steps to another main push with unchanged native inputs and verify
the signed index and every named platform test again.
