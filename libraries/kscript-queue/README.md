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

Design workers for at-least-once delivery. Commit the work before acknowledgement and handle duplicate deliveries idempotently, including timeouts with an unknown outcome. Keep lease values private. The service stores their digests. Payloads and keys are stored as plain text. A service error stops execution. See the [public types](src/types.kscript) and [restart and concurrency tests](../../tests/identity_service.rs).
