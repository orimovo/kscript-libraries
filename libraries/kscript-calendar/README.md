# kscript/calendar

Read and write dates, move them, measure between them and convert fixed UTC offsets with [pure KScript](src/index.kscript). The package has no dependencies or host permissions. It has no clock: the caller supplies the date and offset. It is tested with KScript 0.16.0.

```kscript
import "kscript/calendar" as calendar

let issued: calendar.Date? = calendar.parseDate("2024-01-31")
let due = calendar.addMonths(issued, 1)
echo calendar.formatDate(due) ?? throw Date "Invalid due date"
echo calendar.daysBetween(issued, due)

let local = calendar.parseDateTime("2024-03-01T00:15:00+05:30")
echo calendar.formatDateTime(calendar.toUtc(local)) ?? throw Date "Invalid local time"
```

| I want to | Write |
| --- | --- |
| Move a time | `add(meeting, 1h30m)`, `add(meeting, -2h)` |
| Move a date | `addDays(day, 7)`, `addMonths(day, 1)`, `addSpan(day, "5y10mo")` |
| Measure | `timeBetween`, `daysBetween`, `monthsBetween`, `yearsBetween`, each `(start, end)` |
| Find the ends of a period | `firstDay(day, month)`, `lastDay(day, quarter)`, `startOf(now, week)`, `endOf(now, year)` |
| Write for people | `formatDateAs(day, "ddd d MMM yyyy")`, `formatDateTimeAs(now, "HH:mm")` |
| Read what people type | `parseDateAs("22 Nov 2026", "d MMM yyyy")`, `parseDateTimeAs(text, pattern)` |
| Use Unix timestamps | `fromUnix(seconds)`, `toUnix(value)` |
| Find a week number | `isoWeek(day)` gives `{year, week}` |
| Follow a cron schedule | `nextCron("0 9 * * mon-fri", now)`, `lastCron(…)` |

## Native dates

Every function above that takes a `Date` or a `DateTime` also takes the language's `date` or `datetime` under the same name, and gives a native one back:

```kscript
import "kscript/calendar" as calendar

let issued: date = "2026-11-19"
echo calendar.addMonths(issued, 3)          // 2027-02-19
echo calendar.startOf(issued, quarter)      // 2026-10-01
echo calendar.quarter(issued)               // 4
echo calendar.isWeekend(issued)             // false
```

| Rule | |
| --- | --- |
| New questions | `dayOfMonth`, `dayOfYear`, `quarter`, `week` and `isWeekend`, of a `Date` or a `date` |
| A `datetime` | Is in UTC. `atOffset` gives a `DateTime`, which holds an offset |
| Cron schedules | `nextCron` and `lastCron` choose by the schedule, so they take a `DateTime` only |
| The type must be known | The type of the first value chooses. A record written in place, a bare `null` or a value from a map is `KS_TYPE`: give it its type, as in `let day: calendar.Date = {year: 2026, month: 1, day: 5}` |
| As a value | A name with two forms is no value. Write `fn(day: calendar.Date) => calendar.formatDate(day)` |

## Supported input

The parser accepts a strict ISO 8601 subset. Use ASCII digits, the exact widths and separators below, uppercase `T` and `Z`, and no surrounding whitespace.

| Parser and formatter | Value | Accepted text |
| --- | --- | --- |
| `parseDate`, `formatDate` | `Date` with integer `year`, `month`, `day` | `YYYY-MM-DD` from `0001-01-01` through `9999-12-31` in the proleptic Gregorian calendar |
| `parseTime`, `formatTime` | `Time` with integer `hour`, `minute`, `second` | `HH:MM:SS` from `00:00:00` through `23:59:59`, whole seconds only |
| `parseOffset`, `formatOffset` | Signed integer minutes east of UTC | `Z` or `±HH:MM` through ±14:00 inclusive. Minutes range from 00 to 59. Zero accepts `Z` or `+00:00` and formats as `Z`. The unknown offset `-00:00` is rejected. |
| `parseDateTime`, `formatDateTime` | `DateTime` with `date: Date`, `time: Time`, `offsetMinutes: int` | `YYYY-MM-DDTHH:MM:SS` immediately followed by a required offset |

Invalid text, impossible field values and out-of-range results return `null`. Formatters validate fields even for records constructed by hand. Passing a failed parse to a formatter or date operation propagates `null`. KScript checks field names and types at the interface boundary.

## Arithmetic

- `isLeapYear(year)` applies the Gregorian rule throughout the range and returns false for unsupported years. `daysInMonth(year, month)` returns 28 to 31 or `null` for an invalid year or month.
- `dayOfWeek(date)` returns Monday as 1 through Sunday as 7. `daysBetween(start, end)` returns the signed difference `end - start` in calendar days.
- `addDays(date, days)` and `addMonths(date, months)` accept signed integer deltas. Month shifts clamp the day to the last day of the destination month when needed.
- `add(value, by)` moves a `DateTime` by a duration and keeps its offset. A time holds whole seconds, so the result drops any part of a second.
- `timeBetween(start, end)` is an exact duration and takes offsets into account. `monthsBetween` and `yearsBetween` count whole ones the way a birthday does: 31 January to 28 February is 0 months. All are negative when `end` is earlier.
- `atOffset(value, offsetMinutes)` preserves the instant and adjusts the date and time. `toUtc(value)` selects zero minutes. Parsing checks the local date, so `0001-01-01T00:00:00+00:01` parses successfully but converting it to UTC returns `null`. There are no named zones, daylight saving rules or leap seconds.

## Years and months

A `Span` is a length of time that a duration cannot hold, such as `5y10mo`.

```kscript
import "kscript/calendar" as calendar

const warranty: calendar.Span = "2y6mo"
let bought = calendar.parseDate("2024-08-31")
echo calendar.formatDate(calendar.addSpan(bought, warranty)) // 2027-02-28
echo calendar.spanBetween(bought, calendar.parseDate("2026-10-03")) // 2y1mo3d
```

| Rule | |
| --- | --- |
| Parts | `y`, `mo`, `w`, `d`, in that order, each once. `-` in front goes back: `-1y3d` |
| Order | Years and months move first, clamping the day. Then weeks and days |
| Wrong text | `5m`, `10mo5y` or `1.5y` is refused where it is written |
| `spanBetween(start, end)` | Years, months and days, and `0d` for one day. `addSpan(start, …)` of it gives `end` |

## Periods

```kscript
import "kscript/calendar" as calendar

let now = calendar.parseDateTime("2026-11-19T14:30:00Z")
echo calendar.formatDateTime(calendar.startOf(now, month)) // 2026-11-01T00:00:00Z
echo calendar.formatDateTime(calendar.endOf(now, month)) // 2026-11-30T23:59:59Z
echo calendar.formatDate(calendar.firstDay(now?.date, week, weekStart: 7)) // 2026-11-15
echo calendar.isoWeek(now?.date)?.week // 47
```

A period is `day`, `week`, `month`, `quarter` or `year`. `firstDay` and `lastDay` take and return a `Date`. `startOf` and `endOf` do the same for a `DateTime`, at 00:00:00 and 23:59:59. A week starts on Monday unless `weekStart` gives another day from 1 (Monday) to 7 (Sunday). If a variable has a period's name, write `calendar.Period.month`.

## Patterns

```kscript
import "kscript/calendar" as calendar

let meeting = calendar.parseDateTimeAs("22/11/2026 16:30", "dd/MM/yyyy HH:mm") ?? throw Date "Not a date"
let later = calendar.add(meeting, 1h30m)
echo calendar.formatDateTimeAs(later, "ddd d MMM yyyy HH:mm") // Sun 22 Nov 2026 18:00
echo calendar.formatDateAs(meeting.date, calendar.longDate) // 22 November 2026
echo calendar.parseDateAs("31 Feb 2026", calendar.mediumDate) // null
echo calendar.formatDateAs(meeting.date, "DD/MM/YYYY") catch calendar.PatternError => err.message
```

| Letters | Meaning | 7 March 2026, 14:05:09 |
| --- | --- | --- |
| `d` `dd` | Day | 7, 07 |
| `ddd` `dddd` | Weekday | Sat, Saturday |
| `M` `MM` `MMM` `MMMM` | Month | 3, 03, Mar, March |
| `yy` `yyyy` | Year. Reading `yy` gives 1950 to 2049 | 26, 2026 |
| `H` `HH` | Hour, 0 to 23 | 14, 14 |
| `h` `hh` | Hour, 1 to 12. Reading needs `tt` too | 2, 02 |
| `m` `mm`, `s` `ss` | Minute, second | 5, 05, 9, 09 |
| `t` `tt` | Morning or afternoon | P, PM |
| `f` to `fffffff` | Part of a second. Written as zeros and dropped when read | 0 |
| `K` `zzz` | Offset. `K` writes zero as `Z`, `zzz` as `+00:00` | Z, +00:00 |
| `'at'` `"at"` `\a` | Text to copy. `T`, `Z`, spaces and punctuation need no quotes | at |

| Name | Pattern | Example |
| --- | --- | --- |
| `shortDate` | `dd/MM/yyyy` | 07/03/2026 |
| `mediumDate` | `d MMM yyyy` | 7 Mar 2026 |
| `longDate` | `d MMMM yyyy` | 7 March 2026 |
| `fullDate` | `dddd, d MMMM yyyy` | Saturday, 7 March 2026 |

A name is ordinary text, so `calendar.longDate + ", HH:mm"` adds the time.

| Case | Result |
| --- | --- |
| Text that does not match, a day that does not exist or the wrong weekday | `null` |
| A letter or run not listed, an open quote, a time letter for a `Date` or more than 100 characters | Throws `PatternError` |
| One letter alone, such as `d` | Throws `PatternError`. Write `%d` |
| Reading without a year | Throws `PatternError` |
| Reading without a month, day, time or offset | January, the 1st, 00:00:00 and UTC |
| Capitals in names | Ignored when reading |
| Spaces around the text | `null`. Use `text->trim()` first |

To check a pattern a person typed, write a date with it and catch `PatternError`. Names are in English. [kscript/i18n](../kscript-i18n/README.md) writes long dates in other languages.

## Cron schedules

```kscript
import "kscript/calendar" as calendar

let now = calendar.parseDateTime("2026-11-21T10:00:00Z")
echo calendar.formatDateTime(calendar.nextCron("0 9 * * mon-fri", now)) // 2026-11-23T09:00:00Z
echo calendar.nextCron("0 25 * * *", now) catch calendar.CronError => err.message
```

`nextCron(schedule, after)` gives the next time after a moment, at the same offset. `lastCron(schedule, before)` gives the last one, at or before it. They only calculate. [kscript/timezone](../kscript-timezone/README.md) follows summer time, and [kscript/schedule](../kscript-schedule/README.md) runs things at these times.

| Field | Values |
| --- | --- |
| Minute, hour | 0 to 59, 0 to 23 |
| Day, month | 1 to 31, 1 to 12 or `jan` to `dec` |
| Weekday | 0 to 7 or `sun` to `sat`. Sunday is 0 and 7 |
| Any field | `*`, `1,15`, `9-17`, `*/15`, `5/20` |
| Instead of five fields | `@hourly`, `@daily` or `@midnight`, `@weekly`, `@monthly`, `@yearly` or `@annually` |

When a schedule gives both a day and a weekday, either one is enough. Only a plain `*` leaves a field out: `0 0 */2 * mon` runs on every odd day and every Monday, where some cron programs need both. A malformed schedule, or one over 200 characters, throws `CronError`. One that never runs, such as `0 0 31 2 *`, gives `null`.

## Checked schedules and patterns

A setting, a constant or a field can hold a schedule or a date pattern as its own type. A wrong one is found where it is written, not when it runs.

```kscript
import "kscript/calendar" as calendar

const weekdays: calendar.Cron = "0 9 * * mon-fri"
const invoice: calendar.DatePattern = "dd/MM/yyyy"

let next = calendar.nextCron(weekdays, calendar.parseDateTime("2026-07-04T10:00:00Z"))
echo calendar.formatDateTimeAs(next, invoice)   // 06/07/2026
```

| Type | Refuses, such as | Still found when it runs |
| --- | --- | --- |
| `calendar.Cron` | `60 * * * *`, four fields, `@often` | A range that runs backwards, `5-1` |
| `calendar.DatePattern` | `DD/MM/yyyy`, an open quote, `d` alone, no date or time at all | A run that is too long, `ddddd` |

## Run the locked example

From the repository root, copy the [example](../../examples/calendar/main.kscript) and package into one application directory. The checked-in lock pins the package manifest and source.

```sh
app=$(mktemp -d)
cp -R examples/calendar/. libraries/kscript-calendar "$app/"
(cd "$app" && kscript run main.kscript --locked)
```

The example prints `2024-02-29T18:45:00Z`, `2024-03-02` and `Saturday, 2 March 2024`. Run the [unit cases](src/calendar.test.kscript) and [locked checks](../../examples/calendar/check.py) from the repository root. The standalone builds require Rust and a native linker.

```sh
kscript test libraries/kscript-calendar
python3 -B examples/calendar/check.py "$(command -v kscript)"
```
