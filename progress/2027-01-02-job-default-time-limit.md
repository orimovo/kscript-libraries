# A job has a time limit by default

`kscript/worker` gives every job a time: its own `timeout:`, else the lease of its queue less 5 seconds and never under 1 second. A `failed` has the whole lease. The worker that `kscript` generates applies it, which needs the change to `src/modules/jobs.rs` in `kscript-lang`. With an older KScript nothing changes, and `timeout:` works as before.

A `worker` block in a program of your own has no limit yet.

Check: `python3 -B tests/worker_command.py KSCRIPT SERVICES --only sqlite`, with a KScript that has the change. The new cases fail without it.
