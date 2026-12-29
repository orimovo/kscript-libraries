# Reuse test hosts after changes to compiler planning notes

[Main after Libraries #495](https://github.com/orimovo/kscript-libraries/actions/runs/52548395652)
selected Language 4996fac2. Compared with 0fca9d35, only the contents
of three root files changed. Cargo, the build scripts and the embedded
guide at both reviewed recipes omit PROGRESS.md, SCRATCHPAD.md and
SUGGESTIONS.md. The README and guide chapters remain build inputs.

Only ordinary 100644 versions of those notes can match across content
edits under the existing recipe check. Keep filenames, mode changes
and removals in the key. Review all four root files before adding any
recipe digest. A new Rust reference to a note, an unknown recipe or a
failed scan keeps the complete content hashes. Links and submodules
still require an exact compiler revision.

Run `python3 -B tests/test_pr_host.py`. The new case failed before the
fix. The host, compiler, native, signed source, signed native and cut
release suites passed locally (137 tests). To replay, check out each
Language revision under toolchain and compare `python3 -B tools/pr_host.py key`
with SCURRY_HOST_PROFILE set to packages, cost and desktop in turn.
The three keys differed before the change and matched after it. All
three differed on 07ef402a. A disposable Rust source referring to any
one note prevented reuse in a separate local Git replay. A hosted
run across a planning-only compiler change remains to be measured.
