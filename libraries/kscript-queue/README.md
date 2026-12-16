# kscript/queue

Declare `kscript/service` and `kscript/queue` in the application with `"service": true` on the queue dependency. Set `"jobs"` in the provider's private `kscript-services.json` to an absolute path to a new SQLite database, separate from identity and application SQL. Run the producer and workers with `--service /absolute/path/to/kscript-services` against the same local store.

```kscript
import "kscript/queue" as queue

let name: slug = "daily-report"
let id = queue.enqueue(name, "report-42", maxAttempts: 4, key: "report-42")
let job: queue.Job? = queue.reserve(name, leaseSeconds: 60)
if job != null {
    // This example treats checking the payload as the entire task.
    if job?.payload == "report-42" {
        assert(queue.ack(job))
    } else {
        assert(queue.retry(job, delaySeconds: 30))
    }
}
```

- `enqueue` returns a positive job ID. Queue names are native slugs up to 128 bytes. Payloads are UTF-8 text up to 64 KiB. Delay defaults to zero and accepts 0 to 2592000 seconds. The attempt limit defaults to three and accepts 1 to 100.
- An optional nonempty key of up to 256 bytes deduplicates outstanding jobs in that queue. Submitting the same payload and attempt limit returns the existing ID without rescheduling. A conflict stops execution. Acknowledgement releases the key.
- `reserve` atomically claims the earliest ready job, ordered by ID for ties, or returns null. The default lease is 60 seconds, with a range of 1 to 86400 seconds. Each claim increments `attempts` and issues a new private lease. `expiresAt` is a Unix timestamp in milliseconds.
- `ack(job)` removes a completed job. `retry(job, delaySeconds: 30)` releases a lease and delays the next attempt. Both return false for expired or replaced leases. After the final attempt a retry or lease expiry leaves the row in the store for review. `failed(name)` counts these rows. Retained failures hold their keys until removed by the operator.

Design workers for at-least-once delivery. Commit the work before acknowledgement and handle duplicate deliveries idempotently, including timeouts with an unknown outcome. Keep lease values private. The service stores their digests. Payloads and keys are stored as plain text. A service error stops execution.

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
- `inspectFailed(name, id)` returns the ID, payload and attempt count, or null if the job is no longer failed in this queue. Treat payloads as sensitive. Inspection never returns a lease, lease digest or deduplication key.
- After reviewing the failure, call `retryFailed(name, id)` to reset the attempt count and make the same job ready. The key, ID, payload and attempt limit are preserved. A new reservation issues a fresh lease. Call `forgetFailed(name, id)` to permanently delete the failure and release its key.
- Both mutations return false for an absent job, another queue, an active lease or a job with attempts remaining. Each checks eligibility and writes atomically. A failure can change between inspection and a mutation.

## Schedule a non-overlapping task

```kscript
import "kscript/queue" as queue

let scheduled = queue.schedule("reports", "summary", "generate-summary", everySeconds: 3600)
if scheduled != null { echo "Queued {scheduled}" }
```

Run this script periodically with an external timer. On the first call, the provider enqueues one job immediately. Later calls return null until the interval has elapsed **and** the previous job has been acknowledged or its failure explicitly discarded. Queued, leased, delayed and failed jobs all block another submission. Use a stable task slug of up to 128 bytes. Each queue and task pair has an independent, persistent record. An interval is 1 to 2592000 seconds. The next deadline uses the provider's clock and the interval at successful enqueue. A late call submits just one occurrence. Changing the interval takes effect at the next successful submission.

Concurrent calls share one database transaction for the job and deadline. An expired lease can still cause redelivery of the **same** job. Make its work idempotent. This API provides interval checks. It does not start a scheduler daemon or parse cron expressions.

See the [public types](src/types.kscript) and [concurrency tests](../../tests/identity_service.rs). From the repository root with a matching catalogue, run `python3 -B tests/queue_ops.py /path/to/kscript /path/to/kscript-services` to [kill and recover workers](../../tests/queue_ops.py) on the locked VM and standalone executable.
