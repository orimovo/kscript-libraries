# A written restart: is told apart from a default (15-026, part)

`kscript/run` 0.11.4 marks a setup whose `restart:` was written. The CLI of kscript-lang #594 needs the mark for a service with `"on-failure"`, which is also the default of `run(as: service)`. Deployments are unchanged.

Checked: the plan tests of `kscript/run`, `tests/destinations.py` and `tests/provider_dispatch.py`.
