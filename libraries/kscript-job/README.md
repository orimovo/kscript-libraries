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

Tested by [job-blocks.test.kscript](../../tests/job-blocks.test.kscript) and [job_blocks.py](../../tests/job_blocks.py).

| Piece | Behaviour |
| --- | --- |
| `job Name(queues: [A, B]) { fields, fn handle }` | Declares `interface Name`. `queues` is one to sixteen distinct queue blocks, the first is the default |
| `fn handle(item: Name): bool` | Required, inside the block. `true` acknowledges, `false` or a throw fails the attempt |
| `Name->dispatch(fields…, on:, delay:, key:)` | Queues the job. `on: Mail` must be a listed queue, otherwise `KS_ENUM`. Unknown label `KS_LABEL`, wrong type `KS_TYPE`, failed refinement `KS_REFINEMENT`. `key` dedupes while outstanding |
| `Name->schedule(fields…, every:, on:)` | Queues it on an interval through the queue's own clock |
| `perform`, `decode`, `owns` | Used by the worker |
| `fake()`, `record`, `count` | Record dispatches without a queue, for tests |

Attempts come from the chosen queue's `retries`. After the last one the payload goes to that queue's dead-letter target, see [worker](../kscript-worker/README.md).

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
| A Redis `driver` | List commands in `kscript/redis` |
