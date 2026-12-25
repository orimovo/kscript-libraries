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
| `schedule.run(words, tasks, maxTicks:)` | All of this for a [command](#keep-it-running). Returns its exit code |
| `schedule.stop()`, `schedule.resume()` | Ends every `work` loop on this store, and lets new ones start |

Install [calendar](../kscript-calendar/README.md), [timezone](../kscript-timezone/README.md), [queue](../kscript-queue/README.md) and service beside it, with `"service": true` on `kscript/schedule` and `kscript/queue`. It needs `kscript-services` 0.1.0-rc.17. An older one throws a `ScheduleError` whose `needs` field has that version.

## Keep it running

Put the tasks in `schedule.kscript`, beside `kscript.json`. `kscript make schedule` writes a first one.

```kscript
import "kscript/schedule" as schedule

fn cleanUp() { echo "Cleaning" }

fn main(words?: list<string>): int => schedule.run(words, [
    schedule.call("clean-up", cleanUp, cron: "*/10 * * * *")
])
```

| Command | What it does |
| --- | --- |
| `kscript schedule` | Keeps running and says what it did. Ctrl-C ends it |
| `kscript schedule once` | Does what is due and ends, for cron or a systemd timer |
| `kscript schedule list` | Each task and when it is next. Changes nothing. For a task with `every:` it needs `kscript-services` 0.1.0-rc.28 |
| `kscript schedule run clean-up` | Does one task now. Its times stay as they are |

It takes the options of `kscript run`, so add `--service /srv/app/kscript-services`, or `--service local` while you develop. The command starts the file again about every 15 minutes, each time with a new step budget and the file as it is by then. A scheduler that failed after it had begun is tried again after 10 seconds.

A round has 50,000,000 steps, or `--steps N`, and ends after a function has run, so that each function starts with all of them. `kscript schedule` and a built `schedule.kscript` begin the next round at once. The next look starts with the functions that had no turn yet.

A function's `lease` is also its time: 60 seconds, unless you give a longer task a longer `lease`. One that is not done by then is stopped, also when it only waits for a store, a program or an answer.

```kscript fragment
schedule.call("report", report, cron: "0 3 * * *", lease: 10min)
```

A function that runs out of time or steps ends its round with a log line that names it and the setting that gives it more: `task ran out of time` with `lease`, or `task ran out of steps` with `--steps`. `kscript schedule` goes on with the other tasks, and tries it again when its `lease` is over, in a later `once`. A built program ends with `KS_TIMEOUT` or `KS_STEP_LIMIT`, so let its supervisor start it again.

On a server, build the file and let systemd keep it running:

```sh
kscript build schedule.kscript --out scheduler
./scheduler --service /srv/app/kscript-services
```

```text
[Service]
ExecStart=/srv/app/scheduler --service /srv/app/kscript-services
Restart=always
RestartSec=10
SuccessExitStatus=75
```

Keep `RestartSec`: systemd gives up on a service that starts five times in ten seconds, as this one would while its store is away or stopped.

| Exit code of `schedule.run` | Meaning |
| --- | --- |
| 0 | Done, or ended by `schedule.stop()` |
| 1 | A task failed in `once` or `run` |
| 2 | Words it does not know |
| 75 | Its round is over: start it again |

⚠️ With `Restart=always` systemd also starts it again after `schedule.stop()`. The store still says stop, so it ends each time until `schedule.resume()`.

⚠️ Ctrl-C and a stop by systemd end it at once, also in the middle of a function. That function runs again after its `lease`. `schedule.stop()` lets it finish first.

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
