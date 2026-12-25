# Libraries are tested and released on their own

A28 step 1. A change and its release depend on the newest KScript release, not on kscript-lang main or on a catalogue raise.

| Change | Detail |
| --- | --- |
| Deciding compiler | `libraries.yml` builds the newest `vX.Y.Z` release from source, resolved once by `tools/compilers.py` |
| main | `other-kscript.yml` runs the jobs of `branch.yml` with it. Red stops nothing |
| Unreleased compiler feature | `needs-newer-kscript.txt` with the newest release lets main decide until the next one |
| Catalogue | Built for the release's version. A published package may not drop out by its range |
| Version tags | Wait for `relay`, `cost` and `desktop` too |

Run: `python3 -B tests/compilers.py`.

Open: versions of one library (later steps). `stable_editor` still publishes old libraries under a new number.
