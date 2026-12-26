# No version tag and no catalogue unless every test passed on the commit

The queue can put a pull request on `main` without its own check, so the run on `main` has to hold what `ci-ok` holds.

| Test | Before, a tag waited | Before, a catalogue waited | Now both wait |
| --- | --- | --- | --- |
| `libraries`, `services`, `versions` | Yes | Yes | Yes |
| `companion-linux` | Yes | Yes | Yes |
| `companions`, `desktop`, `programs` | No | Yes | Yes |
| `relay`, `cost` | No | No | Yes |
| `tools/api_check.py` | Not run on `main` | Not run on `main` | Yes |

⚠️ A fault in any of these on `main` now holds version tags and the catalogue until it is repaired. A version tag also waits for the slowest system.

[tests/cut_release.py](../tests/cut_release.py) holds the workflow to it: every job but `ci-ok`, `tag` and `publish` must run before the two that publish, none may be passed over, and none may run for one kind of event only.

| Not changed | |
| --- | --- |
| The `stable_editor` run by hand | It tests the catalogue of the 11.1 base, and still tags the versions of the commit |
| The number of queue checks | A follow-up, once this is on `main` |

Checks on macOS: `tests/cut_release.py`, `actionlint`, `tools/api_check.py` on `main` at `9018186`. No run on `main` has used the new rule.
