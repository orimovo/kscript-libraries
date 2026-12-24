# kscript/timezone

Time zones by name, summer time included, in [pure KScript](src/index.kscript). It needs no host permission: `at` is now when you leave it out, and your own file reads the clock.

```kscript
import "kscript/timezone" as timezone

echo timezone.now("Asia/Tokyo")                                    // the time there
echo timezone.today("America/New_York")                            // the date there
echo timezone.isSummerTime("Europe/London", "2026-07-01T12:00:00Z")  // true
echo timezone.local("Europe/London", "2026-07-01T12:00:00Z")       // 2026-07-01T13:00:00+01:00
echo timezone.momentsOf("Europe/London", "2026-10-25", 1, 30).length // 2
```

| Call | Result |
| --- | --- |
| `now(zone)`, `today(zone)` | The [`datetime`](https://github.com/orimovo/kscript-lang/blob/main/docs/native-types.md#dates-and-times) and the `date` there |
| `local(zone, at)` | The same moment on the clocks there. `at->withOffset(…)` does it for an offset you know |
| `isSummerTime(zone, at)` | Whether the clocks there are set forward for the summer |
| `momentsOf(zone, day, hour, minute, second)` | The moments at which clocks there show this: one, none when they skip it, or two when they go back over it |
| `exists(zone)`, `release` | Whether the name is known, and the IANA release the package holds |

For a scheduler, in seconds since 1970 (`calendar.toUnix`, `calendar.fromUnix`):

| Call | Result |
| --- | --- |
| `nextCron(cron, zone, since, until)`, `lastCron(cron, zone, at, since)` | When a [cron line](../kscript-calendar/README.md#cron-schedules) runs, or null. [The rules for summer time](../kscript-schedule/README.md#when-a-task-runs) |
| `offsetAt(zone, at)` | Minutes east of UTC |
| `spanAt(zone, at)` | The offset, since when and until when it holds, and the ones on either side |

| About | Rule |
| --- | --- |
| Names | Every name of the IANA database, exactly as written there. Another one is a `ZoneError` with the name in `zone` |
| Years | 2000 to 2040. A moment outside is a `ZoneError`. `UTC` has no limit |
| Summer time | An offset ahead of the ones on both sides that holds less than ten months. A change for good is none |
| New rules | A new IANA release is a new version of this package |
| Size | About 50 KB in a program that uses it |

[generate.py](tools/generate.py) writes the data from the zones of the machine it runs on, and downloads nothing. The [test](../../tests/timezone.py) compares every zone with Python's `zoneinfo`, and cron lines around each kind of change with a simulation that looks at every minute.
