# Preflight companion builds

[Run 52271597301](https://github.com/orimovo/kscript-libraries/actions/runs/52271597301) finished its Windows x64 native job 448 seconds after the first job started. It waited 121 seconds to start and ran for 327 seconds. In [job 161649696465](https://github.com/orimovo/kscript-libraries/actions/runs/52271597301/job/161649696465) Cargo built the service program in 163 seconds and then the service test harness in 111 seconds. Linux ARM64 and Apple Silicon ran their combined jobs for 313 and 281 seconds respectively.

The Windows x64 log reported a cache miss on `v0-rust-companions-Windows_NT-x64-89977c05-372ac750`. The main branch stored `v0-rust-windows-x64-companions-Windows_NT-x64-89977c05-372ac750`. The shared key must include the platform and main job name. Linux x64 test dependencies come from companion-linux. Debian builds keep their separate target directories. One main job per platform saves the Cargo dependencies.

Both Windows architectures, Linux ARM64 and macOS ARM64 now build the shipped programs and release test harnesses independently. A test job cannot upload native release files. Both jobs must succeed before packaging. The queue keeps the test filters, warnings policy and release profiles. A miss builds the affected role locally. Main and publication runs still compile their own executables.

Recheck with actionlint, bash -n tools/companions.sh, and python3 -B on tests/test_pr_native.py, tests/cut_release.py, tests/test_list.py and tests/compilers.py. The new regression checks producer and consumer roles against the original executable inventory. The Windows ARM fixture exercises both roles and propagates each test binary's failure. Compare queue delay, active durations, cache hits and total runner minutes for all four pairs in the next hosted run. The extra jobs can increase runner time, especially on cold caches.

Local workflow lint, shell syntax and all 86 Python cases above passed. The scheduler suite needed network access to retrieve its pinned CLI. The hosted timings and exact test-name comparison remain pending.
