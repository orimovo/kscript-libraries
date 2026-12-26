# A10: queues, schedule and cache (first part)

| Row | Change | Test |
| --- | --- | --- |
| 10-050, 03-084 | `job.chain([...])->send()`: each job is queued when the one before succeeded | `tests/job-chain.test.kscript`, `tests/worker_command.py` |
| 10-045 | `return job.giveUp(..)`, `queue.giveUp(..)`: fails for good at once | the same two |
| 10-043 | `queue Q(waits: [10s, 1m], retryFor: 1h)` | `tests/job-chain.test.kscript` |
| 10-040 | `job.current()`: id, attempt, attempts and queue of the running job | the same two, `services/src/jobs/tests.rs` |
| 10-012 | A lease lasts up to a day, a wait up to an hour, `shared.free` ends a dead holder's lease | `tests/shared_state.py`, `services/src/shared/tests.rs` |
| 10-007 | `shared.timeLeft(key)` | the same two |
| 10-028 | The Redis and Valkey plans return the lines of `kscript-services.json` | `providers/*/tests/settings.test.kscript` |

`kscript-services` 0.1.0-rc.33: `shared.free`, `shared.timeLeft`, `queue.holding`, `queue.held`, `queue.giveUp`, leases up to a day.

Behaviour changes:

- A chain is a new payload, `kchain1:`. Every worker of its queue needs the new `kscript/worker`.
- The Redis and Valkey targets lose the `sessions` switch.
- With `local: false` their `settings` prints `rediss://` and `valkeys://` lines and no `privateNetwork` (Robin). The plan still has no TLS: `tlsNote()` says what to add without it, and that it also opens PostgreSQL. The README prints it under the lines: a provider that prints cannot be locked (`KS_OUTPUT`).
- A worker holds its job before its last look at the batch, so no service call stands between that look and the handler (`tests/worker_deaths.py`, parts `counted-*`).
- A job that gives up, or is past `retryFor`, stays failed where it is, with its ID and key. The outcome is `deadLettered`.

Limits:

- A worker that dies between queueing the next job of a chain and removing its own runs its job again. The next job is queued once while it still waits (key `chain-<id>`), else a second time.
- `shared.free` takes no lease: any library with the `shared` grant can end any lock, as it can already change every value.

Checked on macOS with SQLite. PostgreSQL, Redis and Linux, Windows: Branch tests.

Found by the reader (Wenche) on `16a826d` and repaired, with a test for each in `tests/job-chain.test.kscript`: a given-up job moved to another ID and freed its key; a payload too big for a letter was tried again; a batch job without a dead-letter queue answered `retried`; a key of the program's own could swallow the next job of a chain (now an error, no test); a time stayed stored for a failed batch job.

Later parts (compiler or services): 10-047, 10-032, 10-082, 10-064, 10-101, 10-102, 10-067, 10-081, 15-085, 10-044, 14-135.
