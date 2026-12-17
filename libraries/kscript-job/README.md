# kscript/job

Typed background jobs. A `job` block declares the payload as a record. `->dispatch` is checked at compile time and the library encodes it for [kscript/queue](../kscript-queue/README.md). Run jobs with [kscript/worker](../kscript-worker/README.md).

```kscript fragment
import "kscript/job" as job
import "kscript/worker" as worker

type Pages with [int] { min: 1 }

job PlanReading(queue: "reading", attempts: 3, backoff: 30s) {
    title: string,
    pages: Pages,
    note: string?
}

fn plan(ctx: worker.Context, item: PlanReading): bool => item.pages < 500

fn work(): worker.Outcome => worker(queue: "reading") {
    run(PlanReading, plan)
}

PlanReading->dispatch(title: "Dune", pages: 412, note: null, delay: 5m)
PlanReading->schedule(title: "Weekly", pages: 1, note: null, every: 1h)
```

Tested by [job-blocks.test.kscript](../../tests/job-blocks.test.kscript) and [job_blocks.py](../../tests/job_blocks.py).

| Piece | Behaviour |
| --- | --- |
| `job Name(queue:, attempts:, backoff:) { fields }` | Declares `interface Name`. `queue` is a slug, `attempts` is 1–100, `backoff` is the retry delay |
| `Name->dispatch(fields…, delay:, key:)` | Queues the job. Unknown label `KS_LABEL`, wrong type `KS_TYPE`, failed refinement `KS_REFINEMENT`. `key` dedupes while outstanding |
| `Name->schedule(fields…, every:)` | Queues it on an interval through the queue's own clock |
| `bind` | Used by the worker. Decodes a stored payload for `item: Name` |
| `fake()`, `record`, `count` | Record dispatches without a queue, for tests |

## Grants

Declare `kscript/job` with `"service": true` beside `kscript/queue`. A job reaches the queue only through that package, so a missing grant is `KS_GRANT` at lock time and again at run time without `--service`.

## Payload and trust

| Rule | Detail |
| --- | --- |
| Stored form | `kjob1:<Name>:<JSON>`, at most 8,000 characters, nesting up to 8 |
| Content | Data only. Never put credentials or secrets in a job. Anyone who can write the queue can write a payload |
| Decoding | A worker accepts a payload only if it names the registered job, holds exactly the declared fields, and each value has the declared base type. Otherwise the job is retried until the queue keeps it as failed |
| Authority | A payload cannot choose a handler. Only handlers registered with `run(Name, handler)` can run |
| Refinements ⚠️ | The library checks base types, list elements and 18-digit integers. It cannot check refinements, enums or native text types such as `email`. A stored value that breaks one (`Pages`, `Tone`, a bad `email`) stops the worker process (`KS_REFINEMENT`, `KS_ENUM`, `KS_EMAIL`). The job stays leased and the queue retires it after its attempts, so anyone who can write the queue can crash a worker once per attempt. Typed `dispatch` never writes such a value. Restrict queue access and keep `lease` short. A compiler change that sends a failed record check to `reject` would remove this |
| Duplicate delivery | A handler that outlives its lease runs again. Make handlers idempotent, for mail use `key:` and short work |

## Not yet

| Wanted | Waits for |
| --- | --- |
| `fn handle()` inside the block | Typed in-block methods (F20 `interface` methods, or a small hook change) |
| A required field missing from `dispatch` as a compile error | Today it is `KS_THROW` before anything is queued |
| `queue reading(attempts: 3) {}` as its own block value | Lowercase block values inside lifted factories |
