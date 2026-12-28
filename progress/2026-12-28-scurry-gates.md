# Full checks and publication

Keep the original wall-clock relay check before tagging on main. Run the scaled
relay and a disposable virtual clock host built from the selected compiler
at the merge gate. A fixed older clock compiler refused the reviewed HTTP
adapter in run 52253577886. Keep service planning at the start of versions.

Preflight for macOS Intel spent 444 seconds compiling the companion test
harnesses and 416 on desktop tests. Apple Silicon now builds these for x86_64.
The existing ARM builders transfer them in non-publishing CI. Intel checks the
identity, archive and architecture and falls back to local Cargo on any miss.
The harnesses stay sequential while Cargo runs Clippy and doctests.

Local checks passed with actionlint and python3 -B on tests/compilers.py,
tests/cut_release.py, tests/test_pr_host.py, tests/test_pr_native.py,
tests/test_package_schedule.py, tests/releases.py and examples/relay/test_clock.py.
Hosted timings and native execution require the integrated run.

Full hosted trials also exposed stale grammar highlighting and the editor's
handling of CLI check diagnostics. Regenerated the docs grammar and exercised
IDE diagnostics with both exit 1 and legacy exit 3. Verified tests/ide/check.js
against 0.18.0 and the source-built CLI. The current docs examples need the
newer compiler as recorded in needs-newer-kscript.txt.
