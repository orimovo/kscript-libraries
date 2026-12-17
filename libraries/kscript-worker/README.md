# kscript/worker

Run typed [jobs](../kscript-job/README.md). `worker(queue: …) { run(Job, handler) }` reserves one job, decodes it for the matching handler and acknowledges or retries it.

```kscript fragment
import "kscript/worker" as worker

fn plan(ctx: worker.Context, item: PlanReading): bool => item.pages < 500

fn work(): worker.Outcome => worker(queue: "reading", lease: 60s) {
    run(PlanReading, plan)
}

while work().status != worker.Status.idle { }
```

| Piece | Behaviour |
| --- | --- |
| `worker(queue:, lease:, pollMilliseconds:, maxIdlePolls:)` | Reserves at most one job, polling until one arrives, the queue stops or `maxIdlePolls` pass |
| `run(Job, handler)` | Registers the handler. The job must declare the same queue, otherwise the worker throws `WorkerError` before running anything |
| Handler | `fn(ctx: worker.Context, item: Job): bool`. `true` acknowledges. `false` or a thrown failure retries after the job's `backoff` |
| `Outcome.status` | `done`, `retried`, `unknown` (no registered job claimed it) or `idle` |

An unclaimed, malformed or mistyped payload never reaches a handler. It is retried and, after its attempts, kept in the queue's failed list for review. Thrown messages stay in the worker.

Declare `kscript/worker` with `"service": true` beside `kscript/job` and `kscript/queue`. Delivery is at least once, so handlers must be idempotent. See [tests/job-blocks.test.kscript](../../tests/job-blocks.test.kscript).
