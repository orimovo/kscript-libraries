# Use three macOS package workers

On [run 52533733113](https://github.com/orimovo/kscript-libraries/actions/runs/52533733113)
the native failure log fixture took 101 seconds on its own. The other three
workers took 66 to 80 seconds each including setup. Each can run concurrent
groups inside the package script. Give Scurry two slots per worker and count
the native fixture against both slots. The command inventory, tests and
Linux receipt verifier stay the same.

A local replay used the measured command durations from nine successful
main runs through 52533733113. Scurry beta.16 assigned all 52 commands once
in each plan using the median of the preceding five runs where available.
The estimate takes the longest concurrent group plus the serial examples
and editor checks. The longest estimate stayed unchanged on seven runs.
The other two rose by 8 and 15 seconds. This excludes setup, contention
and queue time. Hosted timings still need checking.

Run `python3 -B tests/test_package_schedule.py`, `python3 -B tests/test_list.py`
and `python3 -B tests/cut_release.py` with PyYAML installed. All 82 tests
passed locally, including selected command and receipt checks. The service
list fixture needs access to the pinned KScript download. Actionlint passed
on the worker workflow.

Scurry beta.17 lets the Linux verifier and Apple Silicon producer use one
timing history. Only verified durations cross that boundary. The first
run uses the checked-in times. The hosted cross-platform smoke test
restored all three samples in [Scurry CI](https://github.com/orimovo/scurry/actions/runs/52545824954).

The [Language copy host change](https://github.com/orimovo/kscript-lang/commit/12a58f82c7c1a5e7f8fe82bf38240152188dcaba)
updates two of 36 reviewed compiler inputs, build.rs and src/backend.rs.
Neither reads the runtime catalogue pin. Both audited recipes can omit
that pin, but the actual source bytes still distinguish their binaries.
Every unknown recipe includes the pin. The host tests passed for both
an approved digest and changes to embedded inputs.
