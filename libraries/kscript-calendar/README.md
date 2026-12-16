# kscript/calendar

Parse civil dates, calculate deadlines and convert fixed UTC offsets with [pure KScript](src/index.kscript). The package has no dependencies or host permissions. The caller supplies the date and offset. Use a compiler that lists `int->divFloor` in `kscript describe`.

```kscript
import "kscript/calendar" as calendar

let issued: calendar.Date? = calendar.parseDate("2024-01-31")
let due = calendar.addMonths(issued, 1)
echo calendar.formatDate(due) ?? throw Date "Invalid due date"
echo calendar.daysBetween(issued, due)

let local = calendar.parseDateTime("2024-03-01T00:15:00+05:30")
echo calendar.formatDateTime(calendar.toUtc(local)) ?? throw Date "Invalid local time"
```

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
- `atOffset(value, offsetMinutes)` preserves the instant and adjusts the date and time. `toUtc(value)` selects zero minutes. Parsing checks the local date, so `0001-01-01T00:00:00+00:01` parses successfully but converting it to UTC returns `null`. There are no named zones, daylight saving rules or leap seconds.

## Run the locked example

From the repository root, copy the [example](../../examples/calendar/main.kscript) and package into one application directory. The checked-in lock pins the package manifest and source.

```sh
app=$(mktemp -d)
cp -R examples/calendar/. libraries/kscript-calendar "$app/"
(cd "$app" && kscript run main.kscript --locked)
```

The example prints `2024-02-29T18:45:00Z` and `2024-03-02`. Run the [unit cases](src/calendar.test.kscript) and [locked checks](../../examples/calendar/check.py) from the repository root. The standalone builds require Rust and a native linker.

```sh
kscript test libraries/kscript-calendar
python3 -B examples/calendar/check.py "$(command -v kscript)"
```
