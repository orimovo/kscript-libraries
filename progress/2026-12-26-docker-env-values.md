# `env(set:)` reaches a Docker deployment (row 15-044)

| Change | Detail |
| --- | --- |
| `kscript/docker` 0.6.0 | Writes the values of `env(set:)` and `variables:` into the app's environment in the Compose document. A `$` stays one |
| Refused | A process or Compose control name, `KSCRIPT_ENV`, a text over 4096 characters, over 64 names, a name that is also a secret file of a service |
| `examples/deploy` | New pin and locks |

This brings back the change that 113d36e set aside until the example had new pins. `kscript/systemd` still refuses values: its receiver takes names only.

Checks on macOS with a KScript built from main bd80185f: `tests/docker.py`, `tests/destinations.py`, `examples/deploy/check.py`. Docker was not run.
