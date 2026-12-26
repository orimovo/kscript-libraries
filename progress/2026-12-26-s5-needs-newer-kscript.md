# Until the next release, main of KScript decides

The web libraries of group S1 change `kscript/http`. KScript 0.17.1 refuses that copy, because it has not reviewed it, and it has no typed route segments. So `needs-newer-kscript.txt` names 0.17.1, and [tools/compilers.py](../tools/compilers.py) lets compiler main decide, as before this change. The next release ends that.

⚠️ While the line counts, a change that is red with 0.17.1 for any other reason still passes `ci-ok`. Whoever sets `ready-to-land` reads the Other KScript run and writes in the pull request which failures come from the named reason. Any other failure is that pull request's fault.

Checked on macOS arm64 with a build of kscript-lang `bd80185f`, which says 0.17.1: the params, forms and requests route tests of `feat/a6-routes` stop at the lock with `KS_CALL`, "This compiler has not reviewed this copy of kscript/http". The released 0.17.1 program itself was not run, and the libraries of group S2 were not.

Later the same day: kscript-lang #438 (S1) is on compiler main, and 0.18.0 is the release that brings it. Once 0.18.0 is out, the line counts no more and the file can go. A search of the libraries found no `date` or `datetime` types and no `tidy:` or `check:`, which are in kscript-lang #451 and not in 0.18.0.
