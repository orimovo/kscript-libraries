# A10: queues, schedule and cache (first part)

| Row | Change | Test |
| --- | --- | --- |
| 10-050, 03-084 | `job.chain([...])->send()`: each step is queued when the one before succeeded | planned |
| 10-045 | `throw job.GiveUp(..)` fails a job for good at once | planned |
| 10-043 | `queue Q(waits: [10s, 1m], retryFor: 1h)` | planned |
| 10-040 | `job.current()`: id, attempt, attempts and queue of the running job | planned |
| 10-012 | A lease lasts up to a day and a wait up to an hour | planned |
| 10-007 | `shared.timeLeft(key)` | planned |
| 10-028 | The Redis plan returns the lines of `kscript-services.json` | planned |

Later parts (compiler or services): 10-047, 10-032, 10-082, 10-064, 10-101, 10-102, 10-067, 10-081, 15-085, 10-044, 14-135.
