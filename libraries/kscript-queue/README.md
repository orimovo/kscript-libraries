# kscript/queue

## Queue blocks

```kscript fragment
import "kscript/queue" as queue

queue Dead {}
queue Reading(driver: service, retries: 3, backoff: 30s, lease: 60s, deadLetter: Dead, labels: {team: "books"}) {}
```

| Option | Meaning |
| --- | --- |
| Block name | The queue name in kebab case: `DeadLetters` is `dead-letters` |
| `driver` | Always `service`. [Where the jobs are](#where-the-jobs-are) is a setting of whoever runs the program |
| `retries` | Attempts (1 to 100, default 3) before a job is dead-lettered, or kept as failed without a target |
| `backoff`, `lease` | Delay before a retry, and how long a reserved job stays leased |
| `waits` | `[10s, 1m, 10m]`: a longer wait from try to try, the last one repeats. In place of `backoff` |
| `retryFor` | `1h`: no try starts later than this after the first failure, also when `retries` are left |
| `deadLetter` | Another queue block. It receives the payload with [why it failed](#failed-jobs-and-why) |
| `labels` | An object of up to eight entries, copied into the dead-letter record |

[Jobs](../kscript-job/README.md) list the queues they may run on, `job Digest(queues: [Reading, Mail])`, and [workers](../kscript-worker/README.md) serve one. The string functions below stay the transport and work without blocks. Queue names that start with `ks-` belong to these libraries.

Declare `kscript/service` and `kscript/queue` in the application with `"service": true` on the queue dependency. Set `"jobs"` in the provider's private `kscript-services.json` to the [store](#where-the-jobs-are). Run the producer and workers with `--service /absolute/path/to/kscript-services` against the same store.

```kscript
import "kscript/queue" as queue

let name: slug = "daily-report"
let id = queue.enqueue(name, "report-42", maxAttempts: 4, key: "report-42")
let job: queue.Job? = queue.reserve(name, leaseSeconds: 60)
if job != null {
    // This example treats checking the payload as the entire task.
    if job?.payload == "report-42" {
        if not queue.ack(job) => throw ExampleError "Unable to acknowledge job"
    } else {
        if not queue.retry(job, delaySeconds: 30) => throw ExampleError "Unable to schedule retry"
    }
}
```

- `enqueue` returns a positive job ID. Queue names are native slugs up to 128 bytes. Payloads are UTF-8 text up to 64 KiB without the character U+0000. Delay defaults to zero and accepts 0 to 31622400 seconds (366 days). A retry waits at most 2592000. The attempt limit defaults to three and accepts 1 to 100.
- An optional nonempty key of up to 256 bytes deduplicates outstanding jobs in that queue. Submitting the same payload and attempt limit returns the existing ID without rescheduling. A conflict stops execution. Acknowledgement releases the key.
- `reserve` atomically claims the earliest ready job, ordered by ID for ties, or returns null. The default lease is 60 seconds, with a range of 1 to 86400 seconds. Each claim increments `attempts` and issues a new private lease. `expiresAt` is a Unix timestamp in milliseconds.
- `ack(job)` removes a completed job. `retry(job, delaySeconds: 30)` releases a lease and delays the next attempt. Both return false for expired or replaced leases. After the final attempt a retry or lease expiry leaves the row in the store for review. `failed(name)` counts these rows. Retained failures hold their keys until removed by the operator.

## Where the jobs are

The source of queues, jobs and workers is the same for every store, and never contains or sees an address.

| `"jobs"` in `kscript-services.json` | Use it for |
| --- | --- |
| `"/srv/app/data/jobs.sqlite"` | Any number of processes on one server |
| `"postgresql://jobs:…@db.example.org/app"` | Several servers. Needs `kscript-services` 0.1.0-rc.17. [Setup and promises](../../services/README.md#where-jobs-are-kept) |
| `"rediss://jobs:…@redis.example.org:6380"` | Several servers with Redis 6.2 or newer, or Valkey. Needs `kscript-services` 0.1.0-rc.21. [What it can lose](../../services/README.md#redis-or-valkey) |

Design workers for at-least-once delivery. Commit the work before acknowledgement and handle duplicate deliveries idempotently, including timeouts with an unknown outcome. Keep lease values private. The service stores their digests. Payloads and keys are stored as plain text. When the store does not answer, or refuses, a call throws a `QueueError` whose `code` says why, such as `unavailable`. So a loop can `catch` it and go on.

## More than one store

A queue block names a connection of [`jobsNamed`](../../services/README.md#further-connections). Its jobs, schedules, failed jobs and workers are all there. A queue without one uses `jobs`.

```text
queue Emails {}
queue Reports(connection: "slow") {}
```

| Case | What happens |
| --- | --- |
| Which store a job uses | That of the queue it is dispatched on, so `on:` chooses |
| Functions that take a queue name | `connection: "slow"`, such as `queue.enqueue` |
| A name that the settings do not have | `QueueError` with code `no_connection` |
| A `deadLetter` queue | Same connection as the queues that name it |
| Batches | Jobs may be on any connection. The batch records stay in `jobs` |
| `kscript schedule` | Its stop switch and function tasks stay in `jobs` |
| Job numbers | Each store has its own. `kscript queue show ID QUEUE` says which |

Needs `kscript-services` 0.1.0-rc.35.

## Run a worker

Use `kscript/queue` version `0.1.0-rc.4` with `kscript-services` version `0.1.0-rc.4` or newer. Run this entry as a separate locked application. Its handler puts a validated task in a second queue. Only the application selects the handler. Treat payloads as data and keep the lease out of logs and downstream messages.

```kscript
import "kscript/queue" as queue

fn handle(id: int, payload: string): bool {
    if payload != "generate-summary" { return false }
    return queue.enqueue("outbox", "summary", key: "report-{id}") > 0
}

fn deliver(job: queue.Job) {
    let ok = handle(job.id, job.payload)
    if not queue.finish(job, ok, retrySeconds: 30) => throw ExampleError "Job lease expired"
}

let worker = queue.worker("reports", leaseSeconds: 60, pollMilliseconds: 250, maxIdlePolls: 240)
for turn in 0..100 {
    let job = queue.next(worker)
    if job != null { deliver(job) } else { break }
}
```

`next` tries immediately, then sleeps between empty probes. It returns a job, or null after a stop or the configured number of probes. The example exits after 100 deliveries or roughly a minute idle. `finish` acknowledges success or retries failure with a default delay of 30 seconds. A false result means the lease was lost. Choose a lease long enough to cover the handler. A process crash or handler error leaves the claim to expire.

Run a separate scheduler application against the same store to submit tasks without an external timer.

```kscript
import "kscript/queue" as queue

let count = queue.runSchedule("reports", "summary", "generate-summary", everySeconds: 60, maxAttempts: 3, pollMilliseconds: 1000, maxTicks: 3600)
echo "Queued {count} jobs"
```

The scheduler checks immediately, then waits between checks. It returns the number of submissions on stop or after `maxTicks`. It uses the [same durable interval and overlap rules](#schedule-a-non-overlapping-task) as `schedule`. For both applications, `pollMilliseconds` accepts 10 to 1000 and the probe or tick limit accepts 1 to 86400. The examples show the defaults. Bound each batch to fit the runtime step budget. Use a supervisor to restart completed batches with a delay and to monitor errors.

### Stop and restart

Call `queue.stop("reports")` from a trusted operator application. The stop persists across restarts and prevents further managed claims and scheduler submissions on that queue. A handler can finish its current job. Idle processes observe the stop on their next poll. Call `queue.resume("reports")` before starting fresh workers and schedulers. An old worker stays retired even after an immediate resume. Both calls return true only when they change the state.

These controls coordinate managed runs. Producers, direct `reserve` and `schedule` calls and failure management remain available to trusted applications with access to the store. Keep the controls private and disable automatic restarts during maintenance.

Run `python3 -B tests/workers.py /path/to/kscript /path/to/kscript-services` from the repository root for the [locked VM and standalone tests](../../tests/workers.py).

## Look at your queues

`kscript queue` knows the queue blocks that the main program imports.

```sh
kscript queue --service local
```

| Command | What it does |
| --- | --- |
| `kscript queue` | Ready, delayed, running and failed jobs of each queue |
| `kscript queue list [QUEUE]` | The jobs that wait |
| `kscript queue failed [QUEUE]` | The failed jobs, and why |
| `kscript queue show ID` | One job with its fields |
| `kscript queue retry ID` or `--all` | Runs a failed job again |
| `kscript queue delete ID` or `--all` | Deletes a failed job |
| `kscript queue clear QUEUE` | Deletes the jobs that wait, also the delayed ones |

`clear` and `delete --all` say how many jobs they would delete, and do it with `--yes`. Only `show` prints fields. A list has up to 100 jobs of each queue. `--after ID` shows the next ones. `--json` gives the same as data. The exit code is 0, 1 when nothing was found and 2 for wrong words. It is refused with `KSCRIPT_ENV=prod`.

## Failed jobs, and why

`work` runs one job of a queue block with your function. It tries again after `backoff` and keeps the reason when the attempts are used up. For typed jobs use [kscript/worker](../kscript-worker/README.md), which keeps the same reasons.

```kscript
import "kscript/queue" as queue

queue Letters {}
queue Exports(retries: 2, backoff: 0s, deadLetter: Letters) {}

fn build(text: string): queue.Answer {
    if text == "" => return {ok: false, code: "empty", message: "No name to export"}
    return {ok: true, code: ""}
}

let id = queue.enqueue(Exports.name, "", maxAttempts: Exports.retries)
for turn in 0..10 {
    let result = queue.work(Exports, build, maxIdlePolls: 1)
    if result.status == queue.Ended.idle => break
}
for item in Exports->failures() {
    echo "{item.id}: {item.code} {item.error} {item.message} after {item.attempts} attempts"
}
echo "Running {Exports->rerunAll()} again"
```

| Call on a queue block | What it does |
| --- | --- |
| `Exports->failures(after: 0, limit: 20)` | Failed jobs, oldest first, up to 100 a page: `id`, `job`, `attempts`, `code`, `error`, `message`, `at`, `deadLettered`. No payload |
| `Exports->rerun(id)`, `Exports->rerunAll()` | Queues one or all again with fresh attempts. When two processes do this at once, one of them queues the job and the other skips it, also while a listing moves it |
| `Exports->forget(id)`, `Exports->forgetAll()` | Deletes one or all for good, but not a job that another process is running again right now |
| `Exports->forgetAll(olderThan: 7d)` | Deletes those that failed at least that long ago, each counted once |
| `queue.fail(Exports, held, {job: "", code: "http"})` | Records a failed attempt of a job you reserved yourself |

They cover the jobs kept in the queue and those in its dead-letter queue. Letters of other queues are left alone.

| About | Rule |
| --- | --- |
| Reason | `code`, the error's type and its message, cut to 32, 100 and 500 characters and without control characters. `at` is the store's time in milliseconds |
| Hidden values | A `hidden` value cannot be put in a message. If your code reveals one that is also a field of the error, it is replaced by `[hidden]`. Text made from it, such as a part or its capitals, is not found |
| No reason | `code` is empty when the worker died in its last attempt, or an older version wrote the job. With a dead-letter queue, listing moves such a job there, so it gets a new `id`. `rerun` and `forget` move it too and go on with its letter, so the old `id` works until somebody has listed the failed jobs |
| Dead-letter queue | ⚠️ Listing takes the letters out of reach of a worker on that queue. Use these calls or your own worker there, not both. Jobs there that are no letters stay as they are: no attempt is used and none is deleted. A listing reads each of them that waits, so better give them a queue of their own |
| Older `kscript-services` | With a dead-letter queue the calls need 0.1.0-rc.27. Before that they throw a `QueueError` whose `needs` field has that version when a new letter waits there |
| Safe to repeat | A process that dies halfway never loses a job. At worst it runs twice, so make the work idempotent. A `rerun` that died can be repeated after 30 seconds. List the failed jobs first, as the job can have a new `id`. If somebody removes the job instead, it can still run once. When a worker died right after it wrote a letter, the job also counts as failed in its own queue, from the end of its lease until somebody lists the failed jobs. If somebody ran or removed the letter before that lease ended, the job is listed again, without a reason. The same happens when `forgetAll(olderThan:)` removes a job while somebody else is moving it. ⚠️ The same happens when a listing, `rerun` or `forget` is suspended for more than 30 seconds while it moves a job, and somebody else runs that job meanwhile. A job of a batch is listed twice when its workers died 100 times, once of them right after the letter |

Tests: [queue-insight.test.kscript](../../tests/queue-insight.test.kscript), and [queue_insight.py](../../tests/queue_insight.py), which kills workers at random, and [worker_deaths.py](../../tests/worker_deaths.py), which kills them at each call.

## Give up at once

A handler that knows that another try cannot help returns `queue.giveUp("why")`, or `job.giveUp` in a [typed job](../kscript-job/README.md). The job is not tried again. It is in the failed list with code `gaveUp` and your text, under its own ID and key, or in the dead-letter queue when there is one, and `rerun` works as for any failed job. With `kscript-services` before 0.1.0-rc.34 a job without a dead-letter queue is kept as a letter instead: it gets another ID and its key is free again.

```kscript
import "kscript/queue" as queue

queue Cards(retries: 5, waits: [10s, 1m, 10m], retryFor: 1h) {}

fn charge(number: string): queue.Answer {
    if number == "" => return queue.giveUp("no card number")
    return {ok: true, code: ""}
}

let id = queue.enqueue(Cards.name, "", maxAttempts: Cards.retries)
echo queue.work(Cards, charge, maxIdlePolls: 1).status
```

## Jobs that wait

```kscript
import "kscript/queue" as queue

queue Exports {}

let soon = queue.enqueue(Exports.name, "june")
let later = queue.enqueue(Exports.name, "july", delaySeconds: 3600)
echo Exports->size()
for item in Exports->waiting() { echo "{item.id} is due in {item.dueIn}" }
echo "Deleted {Exports->clear()}"
```

| Call on a queue block | What it does |
| --- | --- |
| `Exports->counts()` | `ready`, `delayed`, `running`, `batch` and `failed`. `batch` counts the jobs of a [batch](../kscript-job/README.md#many-jobs-at-once), which wait in a lane of their own, also one that a dead worker finished and the next worker removes |
| `Exports->size()` | All of them but the failed ones |
| `Exports->waiting(after: 0, limit: 20)` | Ready and delayed jobs by ID, up to 100 a page: `id`, `job`, `attempts`, `dueIn`. No payload, and no jobs of a batch |
| `queue.inspectWaiting("exports", id)` | One of them with its `payload` and `maxAttempts`, or null |
| `Exports->clear()` | Deletes the ready and the delayed ones, frees their keys and returns how many |
| `queue.clearReady("exports")` | Deletes only the ready ones |

Running and failed jobs and the jobs of a batch are never cleared: a batch would wait for them forever. These calls need `kscript-services` 0.1.0-rc.17. With an older one they throw a `QueueError` whose `needs` field has that version, and `clearReady` still works. Test: [queue-waiting.test.kscript](../../tests/queue-waiting.test.kscript).

## Inspect and recover failures

Use the matching `0.1.0-rc.2` or newer provider for failure management and interval scheduling. Enabling `jobs` gives a trusted application all operations on that store. Keep operator actions out of untrusted request handlers and use separate providers for unrelated applications.

```kscript
import "kscript/queue" as queue

let name: slug = "daily-report"
let ids = queue.failedIds(name, limit: 20)
for id in ids {
    let failure: queue.Failure? = queue.inspectFailed(name, id)
    if failure != null {
        echo "Job {id} exhausted {failure?.attempts} attempts"
    }
}
```

- `failedIds(name, after: 0, limit: 20)` lists failed IDs in ascending order. Request 1 to 100 per page and use the last ID as the next exclusive cursor. A running scan can miss an earlier job that fails later. Restart at zero to refresh.
- `inspectFailed(name, id)` returns the ID, payload and attempt count, with `job`, `code`, `error`, `message` and `at` when a [reason](#failed-jobs-and-why) was kept, or null if the job is no longer failed in this queue. Treat payloads as sensitive. Inspection never returns a lease, lease digest or deduplication key.
- After reviewing the failure, call `retryFailed(name, id)` to reset the attempt count and make the same job ready. The key, ID, payload and attempt limit are preserved. A new reservation issues a fresh lease. Call `forgetFailed(name, id)` to permanently delete the failure and release its key. These two take a name, so they do not know a dead-letter queue: for a queue block with one use `rerun` and `forget`.
- Both mutations return false for an absent job, another queue, an active lease or a job with attempts remaining. Each checks eligibility and writes atomically. A failure can change between inspection and a mutation.
- `pruneFailed(name, olderThan: 7d)` permanently deletes this queue's failures at least that old and returns the count. A job's age runs from its last lease deadline or scheduled retry time, rounded up to whole seconds. It needs `kscript-services` `0.1.0-rc.10` or newer. Pruning a failed scheduled job unblocks its schedule. Nothing prunes on its own, so call it from the worker or a periodic task.

## Schedule a non-overlapping task

```kscript
import "kscript/queue" as queue

let scheduled = queue.schedule("reports", "summary", "generate-summary", everySeconds: 3600)
if scheduled != null { echo "Queued {scheduled}" }
```

Run this script periodically with an external timer. On the first call, the provider enqueues one job immediately. Later calls return null until the interval has elapsed **and** the previous job has been acknowledged or its failure explicitly discarded or pruned. Queued, leased, delayed and failed jobs all block another submission. Use a stable task slug of up to 128 bytes. Each queue and task pair has an independent, persistent record. An interval is 1 to 2592000 seconds. The next deadline uses the provider's clock and the interval at successful enqueue. A late call submits just one occurrence. Changing the interval takes effect at the next successful submission.

Concurrent calls share one database transaction for the job and deadline. An expired lease can still cause redelivery of the **same** job. Make its work idempotent. For calendar times in a time zone, and for many tasks in one loop, use [kscript/schedule](../kscript-schedule/README.md).

See the [public types](src/types.kscript) and the [tests that every store passes](../../services/src/jobs/tests.rs). From the repository root with a matching catalogue, run `python3 -B tests/queue_ops.py /path/to/kscript /path/to/kscript-services` to [kill and recover workers](../../tests/queue_ops.py) on the locked VM and standalone executable.
