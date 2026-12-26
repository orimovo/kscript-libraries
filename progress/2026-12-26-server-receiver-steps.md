# The install steps of the receiver can be printed (row 15-048)

| Change | Detail |
| --- | --- |
| `server.receiver(target)` | Returns the shell lines that install the receiver of `kscript/server` and the policy of the target |
| What it does not do | Runs nothing, downloads nothing, holds no key or password. The receiver and the public key are still copied by the person |
| Review of e69924d | The target is required, as a policy printed without it was wrong for a version 1 application. The receiver beside the file is used, wherever the lines run from. A receiver or a policy that differs stops them before any change |
| `kscript/server` 0.6.0 | `release()` in the source names the tag of the receiver. The test compares it with the manifest |

Checks on macOS with a KScript built from main bd80185f: `providers/kscript-server/tests/check.py --native`. The printed lines of a version 1 target ran twice in a throwaway `python:3-slim` container without a network, with stand-ins for `sudo` and `docker`: the receiver accepted the installed policy, and a folder of another account stopped the run. Not tried on a real server.
