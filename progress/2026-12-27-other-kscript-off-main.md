# Other KScript no longer runs on a push to main

Decided by the user on 27 December, to save about 60 runner minutes per merge
(measured before #304).

The run blocked nothing. A queue push stops at its first job because the draft
PR's checks cover the commit, so the other compiler is now tested only by hand or
on a change to the queue policy. While it is compiler main, the compiler's nightly
compatibility run still tests libraries main against it. While
`needs-newer-kscript.txt` counts, the other side is the newest release, and
nothing tests that by itself.

No permission or secret step changed. Check: `python3 -B tests/cut_release.py`
and `python3 -B tests/compilers.py`.
