# kscript/calendar

Months, periods, weeks, patterns and cron lines for the [`date` and `datetime`](https://github.com/orimovo/kscript-lang/blob/main/docs/native-types.md#dates-and-times) of the language, in [pure KScript](src/index.kscript). The package has no dependencies and needs no host permission: where a moment is left out, your own file reads the clock.

```kscript
import "kscript/calendar" as calendar

let issued: date = "2024-01-31"
echo calendar.addMonths(issued, 1)                     // 2024-02-29
echo calendar.firstDay(month, "2026-11-19")            // 2026-11-01
echo calendar.yearsBetween("1990-12-01", "2026-11-19") // 35
echo calendar.formatDateAs(issued, calendar.longDate)  // 31 January 2024
```

| I want to | Write |
| --- | --- |
| Move a date or a time | `day + 7d`, `meeting - 2h`: the language does it. Months: `calendar.addMonths(day, 1)` |
| Measure | `end - start` is a duration. `daysBetween`, `monthsBetween`, `yearsBetween`, each `(start, end)`, count whole ones |
| An age | `yearsBetween(birthday)`. The end is today when left out |
| Find the ends of a period | `firstDay(month)`, `lastDay(quarter, day)`, `startOf(week)`, `endOf(year, at)` |
| Write for people | `formatDateAs(day, "ddd d MMM yyyy")`, `formatDateTimeAs(at, "HH:mm")` |
| Read what people type | `parseDateAs("22 Nov 2026", "d MMM yyyy")`, `parseDateTimeAs(text, pattern)` |
| Read a date that may be wrong | `parseDate(text)`, `parseDateTime(text)`: null when it is no date |
| Use Unix timestamps | `fromUnix(seconds)`, `toUnix(at)` |
| Find a week or a weekday | `isoWeek(day)` gives `{year, week}`, `dayOfWeek(day)` gives 1 (Monday) to 7 |
| Follow a cron schedule | `nextCron("0 9 * * mon-fri")`, `lastCron(…)` |

| About | Rule |
| --- | --- |
| Years | 1 to 9999. `addMonths` and `fromUnix` give null outside, and a week that crosses the edge fails with `KS_DATE` |
| Months | A day the month does not have becomes its last day |
| Whole months and years | Counted as a birthday is: 31 January to 28 February is 0 months. Negative when the end is earlier |
| `isLeapYear(year)`, `daysInMonth(year, month)` | `false` and `null` for a year or month that does not exist |

## Periods

```kscript
import "kscript/calendar" as calendar

let at: datetime = "2026-11-19T14:30:00Z"
echo calendar.startOf(month, at) // 2026-11-01T00:00:00Z
echo calendar.endOf(month, at) // 2026-11-30T23:59:59.999Z
echo calendar.firstDay(week, at.date, weekStart: 7) // 2026-11-15
echo calendar.isoWeek(at.date).week // 47
```

A period is `day`, `week`, `month`, `quarter` or `year`. `firstDay` and `lastDay` give a `date`. `startOf` and `endOf` give a `datetime` at the same offset, at 00:00:00 and 23:59:59.999. Left out, the day is today and the moment is now. A week starts on Monday unless `weekStart` gives another day from 1 (Monday) to 7 (Sunday). If a variable has a period's name, write `calendar.Period.month`.

## Patterns

```kscript
import "kscript/calendar" as calendar

let meeting = calendar.parseDateTimeAs("22/11/2026 16:30", "dd/MM/yyyy HH:mm") ?? throw Date "Not a date"
echo calendar.formatDateTimeAs(meeting + 1h30m, "ddd d MMM yyyy HH:mm") // Sun 22 Nov 2026 18:00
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
| `f` to `fffffff` | Part of a second. Milliseconds are kept, finer digits are zero or dropped | 0 |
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
| A letter or run not listed, an open quote, a time letter for a `date` or more than 100 characters | Throws `PatternError` |
| One letter alone, such as `d` | Throws `PatternError`. Write `%d` |
| Reading without a year | Throws `PatternError` |
| Reading without a month, day, time or offset | January, the 1st, 00:00:00 and UTC |
| Capitals in names | Ignored when reading |
| Spaces around the text | `null`. Use `text->trim()` first |

To check a pattern a person typed, write a date with it and catch `PatternError`. Names are in English. [kscript/i18n](../kscript-i18n/README.md) writes long dates in other languages.

## Cron schedules

```kscript
import "kscript/calendar" as calendar

echo calendar.nextCron("0 9 * * mon-fri", "2026-11-21T10:00:00Z") // 2026-11-23T09:00:00Z
echo calendar.nextCron("0 25 * * *") catch calendar.CronError => err.message
```

`nextCron(schedule, after)` gives the next time after a moment, at the same offset. `lastCron(schedule, before)` gives the last one, at or before it. The moment is now when left out. They only calculate. [kscript/timezone](../kscript-timezone/README.md) follows summer time, and [kscript/schedule](../kscript-schedule/README.md) runs things at these times.

| Field | Values |
| --- | --- |
| Minute, hour | 0 to 59, 0 to 23 |
| Day, month | 1 to 31, 1 to 12 or `jan` to `dec` |
| Weekday | 0 to 7 or `sun` to `sat`. Sunday is 0 and 7 |
| Any field | `*`, `1,15`, `9-17`, `*/15`, `5/20` |
| Instead of five fields | `@hourly`, `@daily` or `@midnight`, `@weekly`, `@monthly`, `@yearly` or `@annually` |

When a schedule gives both a day and a weekday, either one is enough. Only a plain `*` leaves a field out: `0 0 */2 * mon` runs on every odd day and every Monday, where some cron programs need both. A malformed schedule, or one over 200 characters, throws `CronError`. One that never runs, such as `0 0 31 2 *`, gives `null`.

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
