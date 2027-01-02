# kscript/job

Typed background jobs. A `job` block declares the payload as a record, the queues it may run on and its handler. `->dispatch` is checked at compile time. Run jobs with [kscript/worker](../kscript-worker/README.md) on [queues](../kscript-queue/README.md#queue-blocks).

```kscript fragment
import "kscript/job" as job
import "kscript/queue" as queue

type Pages with [int] { min: 1 }

queue Reading(retries: 3, backoff: 30s) {}
queue Mail {}

job PlanReading(queues: [Reading, Mail]) {
    title: string,
    pages: Pages,
    note: string?

    fn handle(item: PlanReading): bool => item.pages < 500
}

PlanReading->dispatch(title: "Dune", pages: 412, note: null, delay: 5m)
PlanReading->dispatch(title: "Emma", pages: 300, note: null, on: Mail)
PlanReading->schedule(title: "Weekly", pages: 1, note: null, every: 1h)
```

Tested by [job-blocks.test.kscript](../../tests/job-blocks.test.kscript), [job-batch.test.kscript](../../tests/job-batch.test.kscript), [job_blocks.py](../../tests/job_blocks.py), [queue_insight.py](../../tests/queue_insight.py) and [worker_deaths.py](../../tests/worker_deaths.py), which stops a worker or a sender before each call that it makes to the store.

| Piece | Behaviour |
| --- | --- |
| `job Name(queues: [A, B]) { fields, fn handle }` | Declares `interface Name`. `queues` is one to sixteen distinct queue blocks, the first is the default |
| `on: OrderPlaced` | Makes the job a listener of an event of [kscript/event](../kscript-event/README.md) |
| `fn handle(item: Name): bool` | Required, inside the block. `true` acknowledges, `false` or a throw fails the attempt |
| `Name->dispatch(fields…, on:, delay:, key:, at:)` | Queues the job. `on: Mail` must be a listed queue, otherwise `KS_ENUM`. Unknown label `KS_LABEL`, wrong type `KS_TYPE`, failed refinement `KS_REFINEMENT`. `key` dedupes while outstanding |
| `Name->schedule(fields…, every:, on:)` | Queues it on an interval through the queue's own clock. For calendar times give `Name->prepare(…)` to [kscript/schedule](../kscript-schedule/README.md) |
| `Name->prepare(fields…, on:, delay:, at:, key:)` | The same job as data, not queued yet. Send it with `->send()` from [kscript/queue](../kscript-queue/README.md), `job.sendAll(list)` or a [batch](#many-jobs-at-once) |
| `perform`, `fieldsOf`, `ran`, `decode`, `owns`, `part`, `standing`, `succeeded`, `mark` | Used by the worker |
| `Name->handle(item)` | Runs the handler here and now, with the data checked first and the rights of your program. Only your own files can. For [tests](#test-a-handler) |
| `fake()` | Records jobs without a queue, for [tests](#see-what-the-code-queued) |

Attempts come from the chosen queue's `retries`. After the last one the payload goes to that queue's dead-letter target, see [worker](../kscript-worker/README.md).

⚠️ A job is stored, so a job block takes no `hidden` field, and no `private set` field from the KScript that tells the library about it.

## At a date and time

```kscript fragment
import "kscript/calendar" as calendar

Report->dispatch(month: "July", at: calendar.parseDateTime("2027-01-01T09:00:00Z"))
```

| `at:` | |
| --- | --- |
| Value | A `calendar.DateTime`, with its offset. Also on `->prepare` |
| Sent later | A prepared job keeps the moment, so `->send()` does not run it later |
| Chain and batch | Only the first job of a chain takes `at:`. The last job of a batch takes none |
| Past | Runs at once |
| Far | At most 366 days ahead, else `JobError`. Over 30 days needs kscript-services 0.1.0-rc.35 |
| Clock | The store's clock counts, so servers with other clocks agree |
| ⚠️ With `delay:` | Give one of the two |

## Many jobs at once

A batch queues many jobs, counts how they end and runs one more job after the last of them.

```kscript
import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/worker" as worker

queue Imports(retries: 3, backoff: 30s) {}
queue Reports {}

job Import(queues: [Imports]) {
    file: int
    fn handle(item: Import): bool => item.file > 0
}

job Report(queues: [Reports]) {
    batch: slug
    fn handle(item: Report): bool {
        let state = job.progress(item.batch)
        echo "{state?.done} done, {state?.failed} failed"
        return true
    }
}

let files = [Import->prepare(file: 1), Import->prepare(file: 2), Import->prepare(file: 3)]
let started = job.batch("books-june", files, whenFinished: Report->prepare(batch: "books-june"))
echo "{started.waiting} of {started.total} waiting"

for turn in 0..3 { let outcome = worker(queue: Imports, jobs: [Import], maxIdlePolls: 1) { } }
let last = worker(queue: Reports, jobs: [Report], maxIdlePolls: 1) { }
echo job.forgetBatch("books-june")
```

| Call | Result |
| --- | --- |
| `job.batch(id, jobs, whenFinished:)` | Queues up to 5,000 prepared jobs under an ID you choose, and returns the progress |
| `job.progress(id)` | `total`, `waiting`, `done`, `failed`, `percent`, `finished`, or null. `waiting` includes running jobs. Once it has `finished`, the last job is queued |
| `job.forgetBatch(id)` | Removes the record of a finished batch, so its ID is free again. A note with its number stays for at least 30 days, so that a job which a dead worker still held is not run again |

| About | Rule |
| --- | --- |
| The last job | Is queued once, when the others have succeeded or failed for good. Read `job.progress` in it. To clean up, call `job.forgetBatch(item.batch)` in it and return `true` |
| A worker dies | Its job runs again after the lease, unless the batch has finished: then the next worker only removes it. Until that, `Imports->counts().batch` can be higher than `waiting` |
| Interrupted `batch` call | Call it again with the same ID and jobs: it goes on where it stopped. A job that ends while two calls send can run again while the batch is open, and counts once. A worker looks before each job whether the batch is still open. Other jobs under that ID are a `JobError` |
| Counted, then run again | ⚠️ A worker that dies between counting its job and removing it leaves the job to the next worker, and a job can be sent twice as above. If that run fails, a job that counts as done can become a dead letter. In the short moment between a worker's last look at the batch and the start of the job, others can end the batch: then this job runs after the last one. Make jobs safe to repeat |
| Many failing jobs, sent again | When about 1,000 jobs of a repeated `batch` call fail in one program, it stops with `KS_STEP_LIMIT`. No job is lost: start the worker again and it goes on |
| Sender died, batch forgotten | ⚠️ The ID is free, so the same call starts a new batch and every job runs again. If your sender can repeat its call, do not forget the batch in its last job. Forget it later |
| Finished batch | `batch` with its ID is a `JobError` until `forgetBatch`, so nothing is skipped in silence. Put a date in the ID, or check `job.progress(id)` first |
| Size | At most 5,000 jobs, and about 1 MB for all of them together, which is the language's limit for one value |
| Order | Batch jobs run when the queue has no other ready job |
| Failed job | It goes to the dead-letter queue, or stays among the queue's [failed jobs](../kscript-queue/README.md#failed-jobs-and-why). Running it again does not change the batch's counts |
| Retries | The queue's `retries`, at most 90. `lost` is the code when a worker died in the last attempt, also just before your code ran |
| Upgrade | ⚠️ Only workers with `kscript/worker` 0.2.0-rc.2 or newer run batch jobs. Older ones leave them alone |

## One job after another

```kscript
import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/worker" as worker

queue Media(retries: 3) {}

job Resize(queues: [Media]) {
    id: int
    fn handle(item: Resize): bool => item.id > 0
}

job Publish(queues: [Media]) {
    id: int
    fn handle(item: Publish): bool {
        let now = job.current()
        echo "try {now?.attempt} of {now?.attempts}"
        return true
    }
}

job.chain([Resize->prepare(id: 7), Publish->prepare(id: 7)])->send()
for turn in 0..2 { let outcome = worker(queue: Media, jobs: [Resize, Publish], maxIdlePolls: 1) { } }
```

| About | Rule |
| --- | --- |
| Order | Each job is queued when the one before succeeded, on its own queue, with its own delay and attempts |
| Failure | A job that fails for good stops the rest. The failed list shows it by name, `rerun` goes on from there, `forget` removes the rest too |
| Look | `kscript queue show ID` names what comes after |
| Size | One to 50 typed jobs, together at most 8,000 characters. Only the first may have a `key` |
| A worker dies | ⚠️ A job can run twice, and so can the job that follows it. Make them safe to repeat |
| A batch | A chain can be the `whenFinished` job or be sent alone, not one of the jobs of a batch |
| Upgrade | ⚠️ Every worker of the queue needs `kscript/worker` 0.2.0-rc.8. Older ones refuse a chain |

## The running job and giving up

| Call, inside `handle` | Result |
| --- | --- |
| `job.current()` | `id`, `attempt`, `attempts` and `queue`, or null outside a worker. Needs `kscript-services` 0.1.0-rc.34. A test that calls `->handle` of such a job runs with `--service local`, else `KS_GRANT` |
| `return job.giveUp("card declined")` | The job fails for good at once, with [this text](../kscript-queue/README.md#give-up-at-once). Needs `kscript-services` 0.1.0-rc.34 to keep its ID and key |

## A time limit, and what to do when a job fails for good

```kscript fragment
job Fetch(queues: [Reading], timeout: 30s) {
    address: string

    fn handle(item: Fetch): bool => item.address != ""
    fn failed(item: Fetch, why: queue.Reason) { echo "gave up on {item.address}: {why.code}" }
}
```

A job without `timeout` has the `lease` of its queue less 5 seconds, and never under 1 second, and `failed` has the whole `lease`. That needs `kscript/worker` 0.2.0-rc.12 and the KScript release after 0.25.0; with an older one there is no limit. `kscript worker` and a built worker stop an attempt that takes longer than `timeout`. It counts as a failed try with the reason `timeout`. The time is shorter than the `lease` of each queue of the job. `failed` runs once when the job has failed for good, after the worker has settled it. Both need the KScript release after 0.19.0. On 0.19.0 and older `timeout` and `failed` do nothing, without an error. A `worker` block and `--jobs now` do neither.

## See what the code queued

Let the code return prepared jobs and send them in one place. A test then reads them and nothing runs.

```kscript
import "kscript/job" as job
import "kscript/queue" as queue

queue Mail {}
job Greet(queues: [Mail]) {
    name: string
    fn handle(item: Greet): bool => true
}

fn signUp(name: string): list<queue.Prepared> => [Greet->prepare(name: name), Greet->prepare(name: name, delay: 7d)]

let seen = job.fake()->addAll(signUp("Ann"))
echo seen->count(Greet)
echo seen->pushed(Greet)[0].name
echo seen.dispatched[1].delaySeconds
```

| Call on `job.fake()` | Result |
| --- | --- |
| `->add(item)`, `->addAll(list)`, `->record(Greet, {name: "Ann"})` | A new record with those jobs |
| `->count(Greet)`, `->pushed(Greet)` | How many, and the fields of each |
| `->collect(Mail)` | What a real `->dispatch` or `batch` queued in the test's own store. It puts the jobs back. That uses up one attempt of each, and a job on its last attempt starts afresh. Delayed jobs are not seen |

A fake does not catch a real `->dispatch`: `collect` reads it from the test's own store. Run no code of yours differently:

```kscript fragment
import "kscript/job" as job
import "../jobs.kscript" as jobs

fn testSignUpQueuesAGreeting() {
    jobs.signUp("Ann")
    let seen = job.fake()->collect(jobs.Mail())
    assert(seen->count(jobs.Greet()) == 1)
    assert(seen->pushed(jobs.Greet())[0].name == "Ann")
}
```

```sh
kscript test --service /path/to/kscript-services --temp-data
```

| | |
| --- | --- |
| `jobs.kscript` | Your own file with `export queue Mail {}`, `export job Greet` and the function that dispatches |
| A queue or job of another file | Is called: `jobs.Mail()` |
| A queue or job in the test file | Only the top level of the file sees its name, not a test function |

## Test a handler

Call it with the fields of the job.

```kscript
import "kscript/job" as job
import "kscript/queue" as queue

queue Covers {}
job Shorten(queues: [Covers]) {
    title: string,
    length: int
    fn handle(item: Shorten): bool {
        echo item.title->slice(0, item.length)
        return item.length > 0
    }
}

echo Shorten->handle({title: "Dune", length: 2})
```

In a test file it is `assert Shorten->handle({title: "Dune", length: 2})`.

| You want to test | Use |
| --- | --- |
| That a job is sent, with its fields | [`job.fake()`](#see-what-the-code-queued) |
| What the handler does | `Shorten->handle({..})` |
| Both together | `kscript test --jobs now`, which runs each job in the line that dispatches it. `->schedule`, a chain, `sendAll` and `batch` stop with an error |
| The real queue | `kscript test --service local`, with a fresh one for each test file |

## Grants

Declare `kscript/job` with `"service": true` beside `kscript/queue`. A job reaches the queue only through that package, so a missing grant is `KS_GRANT` at lock time and again at run time without `--service`.

## Payload and trust

| Rule | Detail |
| --- | --- |
| Stored form | `kjob1:<Name>:<JSON>`, at most 8,000 characters, nesting up to 8 |
| Content | Data only. Never put credentials or secrets in a job. Anyone who can write the queue can write a payload |
| Decoding | A worker accepts a payload only if it names a listed job, holds exactly the declared fields, and each value has the declared base type |
| Handler entry | The handler runs only on a record that passes its own declaration. A broken refinement, enum or native text type such as `email` is a `Type` failure before the handler body runs, so the attempt is `rejected` and the worker keeps running. Needs kscript-lang with the hook record check |
| Authority | A payload cannot choose a handler. Only jobs listed in the `worker` block can run |
| Duplicate delivery | A handler that outlives its lease runs again. Make handlers idempotent, for mail use `key:` and short work |

## Not yet

| Wanted | Waits for |
| --- | --- |
| A required field missing from `dispatch` as a compile error | Today it is `KS_THROW` before anything is queued |
| `dispatch(item, on:)` with the payload as one value | Named fields are the typed form for now |
