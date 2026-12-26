# A failed function of a job, and a time for its handler

The library half of the compiler wave for queues, `feat/wave-queue` of kscript-lang.

| Package | Change |
| --- | --- |
| kscript/job 0.2.0-rc.14 | A block takes `fn failed` |
| kscript/worker 0.2.0-rc.10 | Runs it once a job is kept as failed, and says how long a handler may run |

With an older compiler nothing changes. `python3 -B tests/worker_command.py KSCRIPT KSCRIPT_SERVICES` passed on macOS with SQLite, built from the branch of kscript-lang. PostgreSQL, Redis and Windows were not run.
