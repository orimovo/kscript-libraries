# kscript/worker

Run typed [jobs](../kscript-job/README.md) from one [queue](../kscript-queue/README.md#queue-blocks). `worker(queue: Reading, jobs: [A, B]) { }` reserves one job, decodes it for the job that owns it, runs that job's own `handle` and acknowledges, retries or dead-letters it.

```kscript fragment
import "kscript/worker" as worker

for turn in 0..100 {
    let outcome = worker(queue: Reading, jobs: [PlanReading, Other]) { }
    if outcome.status == worker.Status.idle => break
}
```

| Piece | Behaviour |
| --- | --- |
| `worker(queue:, jobs:, pollMilliseconds:, maxIdlePolls:)` | Reserves at most one job, polling until one arrives, the queue stops or `maxIdlePolls` pass. Lease and backoff come from the queue |
| `jobs` | One to sixteen jobs. Each must list the queue, otherwise `WorkerError` before anything is reserved |
| `Outcome.status` | `done`, `retried`, `deadLettered` or `idle` |
| `Outcome.code` | Why an attempt failed: `rejected` (bad payload), `failed` (handler said false), `threw`, `unclaimed` (no listed job owns it) or `lost` (a worker died in the last attempt of a [batch](../kscript-job/README.md#many-jobs-at-once) job) |

Write the block at the top level of the entry (a loop is fine), because a function cannot see a queue block.

## Retries and dead letters

| Attempt | What happens |
| --- | --- |
| Failure before the last | Retried after the queue's `backoff` |
| Last attempt (`retries`) with `deadLetter:` | The payload moves to the dead-letter queue as `kdead1:<JSON>` and the original is acknowledged |
| Last attempt without a target | The queue keeps the job in its failed list, with the reason beside it |

| Dead-letter field | Content |
| --- | --- |
| `queue`, `job`, `attempts`, `labels`, `payload` | What ran and the original payload |
| `code` | The same as `Outcome.code` |
| `error`, `message` | The thrown error's type, such as `Boom`, and its text, cut to 500 characters |
| `at` | When it failed, in milliseconds on the store's clock |

The message can quote what your code put in it, so restrict access to the dead-letter queue like any queue. Hidden values [stay out](../kscript-queue/README.md#failed-jobs-and-why). The outcome has no message, so it is safe to log. Re-sending a record is a no-op while its first copy is outstanding.

List failed jobs, run them again or delete them with [`Reading->failures()`, `->rerunAll()` and `->forgetAll()`](../kscript-queue/README.md#failed-jobs-and-why).

## Poison payloads

An unclaimed, malformed, mistyped or refinement-breaking payload never reaches a handler. Each is retried, then dead-lettered with code `rejected` or `unclaimed`, and the worker keeps running.

Declare `kscript/worker` with `"service": true` beside `kscript/job` and `kscript/queue`. Delivery is at least once, so handlers must be idempotent. See [tests/job-blocks.test.kscript](../../tests/job-blocks.test.kscript) and [tests/job-batch.test.kscript](../../tests/job-batch.test.kscript).
