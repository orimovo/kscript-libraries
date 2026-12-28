# A job's time limit and `failed`

`kscript/job` 0.2.0-rc.16 takes `timeout:` and `fn failed`, and `kscript/worker` 0.2.0-rc.11 settles an attempt that the host stopped. What settles it stays in the worker's process, so no copy of a held job is written to the store. The host half is in kscript-lang, on the branch of the same name. No package calls a new host operation, so both compile with the newest release, where jobs run as before.

## Checks

On Linux x64 with a compiler from the kscript-lang branch and SQLite: `worker_command.py` without its `--service local` part, `job_blocks.py`, `workers.py`, `worker_deaths.py`, `schedule.py` and `queue_insight.py`. The new cases of `worker_command.py` run only with a compiler that has `--max-time`.

`worker_command.py` skipped itself before: it asked the menu of `context`, which has no `worker` outside a project.

## Not verified

PostgreSQL, Redis, macOS and Windows.
