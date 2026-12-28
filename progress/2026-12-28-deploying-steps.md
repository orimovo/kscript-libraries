# Programs that run before a deployment (15-031, part)

`kscript/run` 0.11.5 takes `steps(deploy: [..])`. The CLI of kscript-lang runs those programs before the plan of `kscript deploy`, each with a grant of its own. See [the README](../libraries/kscript-run/README.md).

Checked: `tests/destinations.py`. There is no `serving()` hook.
