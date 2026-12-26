# kscript/worker

Runs typed [jobs](../kscript-job/README.md) from their [queues](../kscript-queue/README.md#queue-blocks). Put them in a file of their own, `jobs.kscript`.

```kscript fragment
import "kscript/job" as job
import "kscript/queue" as queue

export queue Reading(retries: 3, backoff: 30s) {}

export job Plan(queues: [Reading]) {
    title: string

    fn handle(item: Plan): bool {
        echo "Planning {item.title}"
        return true
    }
}
```

Import it from your main program, `main.kscript`.

```kscript fragment
import "kscript/job" as job
import "./jobs.kscript" as jobs

echo jobs.Plan->dispatch(title: "Dune")
```

Then send a job, and run it.

```sh
kscript run main.kscript --service local
kscript worker once --service local
```

`kscript worker` without `once` keeps running. See [its words and rules](https://github.com/orimovo/kscript-lang/blob/main/docs/queues.md#run-the-jobs). On a server, build it with `kscript build worker --out worker`, and see [what then differs](https://github.com/orimovo/kscript-lang/blob/main/docs/queues.md#on-a-server). It needs KScript with `kscript worker` and this package from 0.2.0-rc.4.

| About `kscript worker` | Rule |
| --- | --- |
| Which jobs | Every job in a file that the main program imports, and in the main program. None that a package declares |
| Which rights | Your program calls the handler, so it has the rights that you give the command, such as `--read covers` |
| Which queue goes first | The one that is first in `--queue Mail,Reading`. A later one gets a turn when the ones before it have nothing ready |
| What it shows | The job, its number, the attempt and why it failed, by code or type. Never a field or a message |
| Time of a job | The `lease` of its queue, from KScript 0.19. A handler still running then is stopped, the attempt is used and the worker goes on |

## One job from your own program

`worker(queue: Reading, jobs: [A, B]) { }` reserves one job, decodes it for the job that owns it, runs that job's own `handle` and acknowledges, retries or dead-letters it.

```kscript fragment
import "kscript/worker" as worker

for turn in 0..100 {
    let outcome = worker(queue: Reading, jobs: [PlanReading, Other]) { }
    if outcome.status == worker.Status.idle => break
}
```

The library calls the handler here, so a handler that reads a file or the environment stops the program with `KS_GRANT`. Run those with `kscript worker`.

| Piece | Behaviour |
| --- | --- |
| `worker(queue:, jobs:, pollMilliseconds:, maxIdlePolls:)` | Reserves at most one job, polling until one arrives, the queue stops or `maxIdlePolls` pass. Lease and backoff come from the queue |
| `jobs` | One to sixteen jobs. Each must list the queue, otherwise `WorkerError` before anything is reserved |
| `take`, `settle`, `answered`, `threw`, `refused` | Used by `kscript worker` |
| `Outcome.status` | `done`, `retried`, `deadLettered` or `idle` |
| `Outcome.code` | Why an attempt failed: `rejected` (bad payload), `failed` (handler said false), `threw`, `gaveUp` ([`job.giveUp`](../kscript-job/README.md#the-running-job-and-giving-up)), `unclaimed` (no listed job owns it) or `lost` (a worker died in the last attempt of a [batch](../kscript-job/README.md#many-jobs-at-once) job) |

Write the block at the top level of the entry (a loop is fine), because a function cannot see a queue block.

## Retries and dead letters

| Attempt | What happens |
| --- | --- |
| Failure before the last | Retried after the queue's `backoff`, or the next of its [`waits`](../kscript-queue/README.md#queue-blocks) |
| `job.giveUp`, or the next try is later than `retryFor` | As the last attempt, and the outcome is `deadLettered` also without a target |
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

Declare `kscript/worker` with `"service": true` beside `kscript/job` and `kscript/queue`. Delivery is at least once, so handlers must be idempotent. See [tests/worker_command.py](../../tests/worker_command.py), which also runs the first example, [tests/job-blocks.test.kscript](../../tests/job-blocks.test.kscript) and [tests/job-batch.test.kscript](../../tests/job-batch.test.kscript).
