# kscript/timezone

Time zones by name, summer time included, in [pure KScript](src/index.kscript). It has no clock and needs no host permission. All moments are seconds since 1970.

```kscript
import "kscript/calendar" as calendar
import "kscript/timezone" as timezone

let now = calendar.toUnix(calendar.parseDateTime("2026-07-01T06:30:00Z")) ?? throw Clock "No time"
echo calendar.formatDateTime(timezone.local("Europe/London", now)) // 2026-07-01T07:30:00+01:00

let next = timezone.nextCron("0 7 * * mon-fri", "Europe/London", now, now + 7 * 86400)
if next != null { echo calendar.formatDateTime(calendar.fromUnix(next)) } // 2026-07-02T06:00:00Z

echo timezone.instantsOf("Europe/London", {year: 2026, month: 10, day: 25}, {hour: 1, minute: 30, second: 0}).length // 2
```

| Call | Result |
| --- | --- |
| `offsetAt(zone, at)` | Minutes east of UTC |
| `local(zone, at)` | The date and time there, with the offset |
| `instantsOf(zone, date, time)` | The moments at which clocks there show this: one, none when they skip it, or two when they go back over it |
| `nextCron(cron, zone, since, until)`, `lastCron(cron, zone, at, since)` | When a [cron line](../kscript-calendar/README.md#cron-schedules) runs, or null. [The rules for summer time](../kscript-schedule/README.md#when-a-task-runs) |
| `spanAt(zone, at)` | The offset, since when and until when it holds, and the ones on either side |
| `exists(zone)`, `release` | Whether the name is known, and the IANA release the package holds |

## The zone of a project

Declare one setting of the type `timezone.Zone`. Give it in `.env`, such as `TIMEZONE=Europe/London`, or in `kscript.json`.

```kscript
import "kscript/calendar" as calendar
import "kscript/settings" as settings
import "kscript/timezone" as timezone

settings App { timezone: timezone.Zone = "UTC" }

echo calendar.formatDateTime(timezone.local(App.timezone, 1782887400))
```

It prints `2026-07-01T06:30:00Z`. With `TIMEZONE=Europe/Londn` the program does not start.

| About | Rule |
| --- | --- |
| Names | Every name of the IANA database, exactly as written there. Another one is a `ZoneError` with the name in `zone` |
| Years | 2000 to 2040. A moment outside is a `ZoneError`. `UTC` has no limit |
| New rules | A new IANA release is a new version of this package |
| Size | About 50 KB in a program that uses it |

[generate.py](tools/generate.py) writes the data from the zones of the machine it runs on, and downloads nothing. The [test](../../tests/timezone.py) compares every zone with Python's `zoneinfo`, and cron lines around each kind of change with a simulation that looks at every minute.
