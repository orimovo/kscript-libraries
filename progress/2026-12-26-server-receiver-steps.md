# The install steps of the receiver can be printed (row 15-048)

| Change | Detail |
| --- | --- |
| `server.receiver(name:, folder:, user:, target:)` | Returns the shell lines that install the receiver of `kscript/server`. With `target` they write its policy too |
| What it does not do | Runs nothing, downloads nothing, holds no key or password. The receiver and the public key are still copied by the person |
| `kscript/server` 0.6.0 | `release()` in the source names the tag of the receiver. The test compares it with the manifest |

Checks on macOS with a KScript built from main bd80185f: `providers/kscript-server/tests/check.py --native`. The printed lines of a version 1 target ran twice in a throwaway `python:3-slim` container without a network, with stand-ins for `sudo` and `docker`: the receiver accepted the installed policy, and a folder of another account stopped the run. Not tried on a real server.
