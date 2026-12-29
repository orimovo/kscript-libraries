# Release runners after a queue replacement

Milestone 0. A closed queue draft can leave its push workflow running while
the next draft waits for the same Macs. Language draft [#811](https://github.com/orimovo/kscript-lang/pull/811)
was replaced by #812. Its [push](https://github.com/orimovo/kscript-lang/actions/runs/52550751558)
was cancelled manually after verifying the exact branch and SHA.

Use the opt-in Scurry queue guard for future closures. On a squash merge,
try verified Preflight reuse only with identical trees and matching provenance.
Local builds remain the fallback. No test or release gate changes.

Share only the compressed pinned KScript tool on Apple Silicon package workers. Only main saves the archive. The tool wrapper still checks SHA-256 on each use. Workflow changes invalidate the signed native recipe, so the first run requires a clean rebuild.

Check with `python3 -B tests/test_pr_host.py`.
Hosted timing and automatic cancellation after a real replacement still need verification.

182 tests passed across nine suites including signed native reuse and release checks.
