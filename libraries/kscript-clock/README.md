# kscript/clock

What time it is, for a script or an application. No right, lock or provider is needed, also in a package that uses it.

```kscript
import "kscript/clock" as clock
import "kscript/calendar" as calendar

echo calendar.formatDateTime(clock.now())                    // 2026-12-25T16:18:36Z
echo calendar.formatDateTime(clock.now(offsetMinutes: 60))   // 2026-12-25T17:18:36+01:00
echo calendar.formatDate(clock.today())                      // 2026-12-25
echo clock.isPast({year: 2000, month: 1, day: 1})            // true
echo clock.millis()                                          // 1798215516880
```

| Function | Gives |
| --- | --- |
| `millis()` | Unix time in milliseconds, the clock of `kscript/cache` and of expiry times |
| `now(offsetMinutes: 0)` | A `calendar.DateTime`, in whole seconds |
| `today(offsetMinutes: 0)` | A `calendar.Date` |
| `isPast(date)`, `isFuture(date)`, `isToday(date)` | Compared with today. Each takes `offsetMinutes:` too |
| `freeze(at: millis)` | In a test only: holds the clock. `at: null` lets it go |

| Rule | Detail |
| --- | --- |
| Zone | ⚠️ UTC unless you give `offsetMinutes`, from -840 to 840. The zone of the machine is not read. [kscript/timezone](../kscript-timezone/README.md) knows the offsets of named zones |
| Errors | `ClockError` for an offset or a date that does not exist |
| Source | The system clock, which can jump. For a delay, do not rely on two readings |

## Test with a fixed time

```text
import "kscript/clock" as clock

fn testNewYear() {
    clock.freeze(at: 1767225599000)   // 2025-12-31T23:59:59Z
    assert(clock.today() == {year: 2025, month: 12, day: 31})
}
```

The hold ends with the case, and reaches every package that reads the clock. Outside `kscript test` it stops the program with `KS_TEST_ONLY`.

## Wait, and move time in a test

`clock.sleep(2s)` waits. In a test, `clock.freeze(at: ..)` holds the clock and `clock.advance(by: 1h)` moves it on, as if the time had passed.
