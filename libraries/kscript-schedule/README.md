# kscript/schedule

Do things at calendar times or at an interval. Many servers can run the same scheduler: the store gives each time to one of them.

```kscript
import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/schedule" as schedule

queue Mail {}
job Digest(queues: [Mail]) {
    kind: string
    fn handle(item: Digest): bool => true
}
fn cleanUp() { echo "Cleaning" }

let tasks = [
    schedule.job(Digest->prepare(kind: "daily"), cron: "0 7 * * mon-fri", zone: "Europe/London"),
    schedule.job(Digest->prepare(kind: "hourly"), every: 1h, name: "hourly"),
    schedule.call("clean-up", cleanUp, cron: "*/10 * * * *")
]
for line in schedule.runDue(tasks) { echo "{line.name}: {line.reason}" }
```

| Call | What it does |
| --- | --- |
| `schedule.job(prepared, cron:, zone:, late:, overlap:, name:)` | Queues a [job](../kscript-job/README.md) at calendar times. A [worker](../kscript-worker/README.md) runs it |
| `schedule.job(prepared, every:, name:)` | Queues it at an interval, exactly like `Job->schedule` |
| `schedule.call(name, function, cron:, zone:, late:, lease:)` | Calls a function in the scheduler. For short work |
| `schedule.runDue(tasks)` | Looks once, does what is due and returns a line for each task. Start it every minute with the system's timer |
| `schedule.work(tasks, report, pollMilliseconds:, maxTicks:)` | Keeps looking, once a second for an hour unless told otherwise. `report` is called with each line that is not `idle` or `taken`. Returns how often a task fired |
| `schedule.stop()`, `schedule.resume()` | Ends every `work` loop on this store, and lets new ones start |

Install [calendar](../kscript-calendar/README.md), [timezone](../kscript-timezone/README.md), [queue](../kscript-queue/README.md) and service beside it, with `"service": true` on `kscript/schedule` and `kscript/queue`. It needs `kscript-services` 0.1.0-rc.17. An older one throws a `ScheduleError` whose `needs` field has that version.

## When a task runs

| About | Rule |
| --- | --- |
| Cron line | Five fields, as [kscript/calendar](../kscript-calendar/README.md#cron-schedules) reads them. Anything else is a `CronError` before the store is asked, also seconds, `L`, `W`, `#`, `?` and `@reboot` |
| `zone` | An IANA name such as `Europe/London`. Without one it is UTC. An unknown name is a `ZoneError` |
| Clocks go forward | `30 1 * * *` runs at the moment the clocks jump when they skip 01:30. All times that one jump skips are one run |
| Clocks go back | `30 1 * * *` runs the first time clocks show 01:30, not the second |
| Hour field `*` or `*/2` | Follows the time that passes: nothing is added when clocks jump, and a repeated hour runs twice |
| First look | Records the present. Nothing from before is due |
| Nobody looked in time | The newest missed time still runs when it is at most `late` old: 1 hour, or 0 seconds to 30 days. Older ones and all but the newest are left out |
| The last job still waits or runs | The time is left out, unless `overlap: true`. A job that failed for good is not in the way |

| `line.reason` | Meaning |
| --- | --- |
| `none` | It fired. `id` is the queued job |
| `idle`, `taken` | Nothing is due, or another scheduler has it |
| `overlap` | Left out, as the last job is not done |
| `stopped` | The job's queue is stopped. It is offered again until it is too late |
| `threw` | The function threw. `error` is the error's type. It is offered again after `lease` |

## Good to know

| About | Rule |
| --- | --- |
| Delivery | At least once, as for any job. A function whose process dies, that throws or that takes longer than its `lease` (60 seconds) runs again, so make it safe to repeat |
| Names | A task keeps its record under its name and the job's queue. A job's is its own name in small letters. Two tasks in one list with one name are a `ScheduleError` |
| Changing a cron line | The record stays, so at most one time that has just passed runs |
| Clock | The store's, not the server's |
| Size | One to 64 tasks. A loop shares its [step budget](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md) with the functions it calls, so restart it from a supervisor |
| Years | Zones are known from 2000 to 2040. Later is a `ZoneError`, never a silent UTC |

`kscript/timezone` tells when a line runs next, without a store. Tests: [schedule.test.kscript](../../tests/schedule.test.kscript), [schedule.py](../../tests/schedule.py) and [timezone.py](../../tests/timezone.py).
