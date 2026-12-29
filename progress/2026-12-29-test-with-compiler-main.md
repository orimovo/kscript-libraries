# Libraries are tested with KScript main

Decided 29 December (user). It replaces the [25 December decision](2026-12-25-independent-release.md) to release libraries with the newest KScript release.

| Change | Now |
| --- | --- |
| Deciding compiler | kscript-lang main, resolved once for each run |
| The newest release | Report only, in `other-kscript.yml` |
| `needs-newer-kscript.txt` | Gone |
| Catalogue | `testedCompiler` holds the full commit. The range filter still uses the newest release |
| Workers | Accept main or a proven ancestor of it, never another commit |

Permissions, signing and the digest checks before signing are unchanged.

Run: `python3 -B tests/compilers.py` and `python3 -B tests/catalog.py`.
