# Test a missing app runtime locally

[The Intel desktop test](https://github.com/orimovo/kscript-libraries/actions/runs/52571328979/job/162664114876)
exceeded the 60 second subprocess deadline on the deliberately missing
`--target amiga`. The empty parts lookup can fall through to requesting
SHA256SUMS from the language release with a 600 second limit. The log
shows the timed out command, without a network trace.

Use KScript's no-download environment setting only for this command.
The test now requires a nonzero exit, KS_APP and the message identifying
the missing runtime. A generic failure used to pass. Both positive builds
with local parts, display checks, installation, shell integration, and the
60 second deadline are unchanged. No test relies on a published Amiga runtime.

Run `python3 -B tests/test_list.py` and `python3 -B tests/cut_release.py`.
All 35 and 46 tests passed locally. The negative case ran three times
with the 0.22.0 host, a temporary copy of the project from tests/app_program.py,
a local lock, an empty parts directory and /usr/bin/false as the unused
desktop path. Each returned the expected diagnostic within 21 ms.
The full graphical suite still needs the hosted systems.
