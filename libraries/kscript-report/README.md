# Failures and log lines to Sentry, a web address, mail or a file

`kscript/report` sends what you caught to Sentry or to an address of your own, through [`kscript/client`](../kscript-client/README.md), by [mail](../kscript-mail/README.md) or to the log.

```kscript
import "kscript/report" as report

error Payment { code: string }

let errors = report.sentry("https://abc123@o1.ingest.sentry.io/42", environment: "production", release: "1.4.2")

fn checkout(order: int) {
    throw Payment "No money" { code: "declined" }
}

try {
    checkout(7)
} catch err {
    let sent = errors->send(report.failure(err, where: "checkout", fields: {order: 7}))
    if not sent.ok { echo "Not reported: {sent.code}" }
    echo "Checkout failed"
}
```

| Call | Does |
| --- | --- |
| `report.to(target, environment:, release:)` | The target that one setting names, see below |
| `report.sentry(dsn, environment:, release:)` | Sentry, or a server that speaks its protocol |
| `report.webhook(url, headers:)` | Gets `{"entries": [..]}` as JSON, with `Content-Type: application/json` unless you give one |
| `report.failure(err, where:, fields:, message:)` | An entry of a caught error: its type, code and message, nothing else of it. `message: false` leaves the text out |
| `fn f(..)->watched(url, where)` or `->watchedBySentry(dsn, where)`, with `import "kscript/report" as report { watched }` | Sends every failure of `f` that can be caught, then passes it on. A failure that cannot be caught, such as a wrong index in `list[5]`, is not sent. The address is written in the program or is a `const`. It waits at most 2 s. Without `--service` the program stops with `KS_GRANT`. Not for a route that anyone can call |
| `report.entry(message, level:, where:, fields:)` | A line to send: `debug`, `info`, `warn` or `error` |
| `target->send(entry)` | Waits for the answer. `ok`, `code`, `status`, `sent` |
| `target->sendAll(entries)` | At most 100. One request to a web address, one for each entry elsewhere |
| `target->start(entry)` | Does not wait, so a page answers at once. It is given up after 3.5 s. False when it was not sent |
| `report.fromLog(line, least:)` | The entry of a JSON line of `--log-file`, or null below `least`, `error` when left out |
| `entry->line()` | The entry as one line of JSON, with its time |

## One setting

```kscript
import "kscript/report" as report
const errorsTo = "mail"

let errors = report.to(errorsTo)
let sent = errors->send(report.entry("Stock is low", level: "warn"))
```

| The setting | Goes to | Grant it with |
| --- | --- | --- |
| `https://KEY@host/PROJECT` | Sentry | The host in `origins` of `kscript-services.json` |
| Another `https://` or `http://` address | That address | The host in `origins` |
| `mail` | The people of `mail.errors`, grouped, see [failures by mail](../kscript-mail/README.md#failures-by-mail). Type, code, place and message only, no fields | `mail` in `kscript-services.json` |
| `log` or "" | A line of [`kscript/log`](../kscript-log/README.md): standard error, or the file of `--log-file` | `--log-file` for a file |

Another text is `ReportError` with `code` `target`. The text is not in the error.

## Log lines and failures that nothing caught

The server writes a line for each request that fails, also for a wrong index or a time-out that no `catch` sees, and for each call of `kscript/log`. Start it with `--log-file app.log`. A program of its own sends those lines on:

```kscript
import "kscript/report" as report
import "kscript/io" as io

let errors = report.to("mail")
var seen = io.readTextOrNull("sent.txt")?->toInt() ?? 0
var at = 0
for line in io.lines("app.log") {
    at += 1
    if at <= seen { continue }
    let entry = report.fromLog(line, least: "error")
    if entry != null {
        if not errors->send(entry).ok { break }
    }
    seen = at
}
io.replaceText("sent.txt", "{seen}")
```

Run it with `--read` and `--edit` for the folder of both files, from a timer of the system or a [schedule](../kscript-schedule/README.md). A line it could not send is tried again next time, so one that can never be sent holds back all that follow: look at the `code`. Do not send the lines of a file to `log` in that same file, which goes round in circles. After you move the log file away, delete `sent.txt`. A line of a request has the route, the type of the failure and the place, and never the message of the error.

## A file for each day

```kscript
import "kscript/report" as report
import "kscript/clock" as clock
import "kscript/calendar" as calendar
import "kscript/io" as io

let day = calendar.formatDate(clock.today())
let line = report.entry("Stock is low", level: "warn", fields: {left: 2})->line()
io.appendText("errors-{day}.jsonl", line + "\n")
```

Run it with `--edit logs`, the folder that takes the files.

## Set it up

```json
{
  "kscript/report": {"path": "kscript-report", "service": true},
  "kscript/client": {"path": "kscript-client", "service": true},
  "kscript/calendar": {"path": "kscript-calendar"},
  "kscript/http": {"path": "kscript-http"},
  "kscript/log": {"path": "kscript-log"},
  "kscript/random": {"path": "kscript-random"},
  "kscript/service": {"path": "kscript-service"}
}
```

The operator lists the host in `kscript-services.json`, as for any call of `kscript/client`: `{"origins": ["https://o1.ingest.sentry.io"]}`.

## Rules

| About | Rule |
| --- | --- |
| Delivery | `send`, `sendAll` and `start` answer and do not throw when an entry cannot be delivered or its fields cannot be JSON (`input`). More than 100 entries is `ReportError`, and `line()` fails for such fields |
| Hidden values | Left out of `fields`. Other fields of an error are never sent. A code that is no text or number is left out |
| The target | Its address and headers cannot be read or printed, so a key stays in it |
| ⚠️ Secrets | A message that your code put a revealed secret into goes out as it is |
| `mail` | `code` is `off` when `mail.errors` names nobody, else the code of the provider. A provider that only logs mail writes one `warn` line |
| Mail and time | `timeout` is for all entries together. When the mail server has not answered in it, the answer is `ok` with `code` `pending`: the provider has the failure and sends it. Entries for which no time was left are not handed over: `code` `timeout`, and `sent` says how many were. `start` does not wait for the mail server. With an older service program the first answer can take up to 4 s |
| A DSN | Anything else is `ReportError` with `code` `dsn`. The old secret part of a DSN is not sent |
| `start` | It is sent once, waits at most 3.5 s and keeps at most 4 KiB of the answer, which nobody reads. A script that ends right after may not send it: use `send` there |
| Sizes | A message is cut at 8,000 characters. ⚠️ Entries whose JSON is over 1 MiB stop the program with `KS_VALUE_LIMIT`: send fewer at once |
| Personal data | An error's message can quote what a visitor typed, and it leaves your server. `message: false` still sends the type and code |
| Uncaught failures | Only what you catch is sent. Wrap the call that can fail |

Check: `python3 -B tests/report.py /path/to/kscript /path/to/kscript-services`.
