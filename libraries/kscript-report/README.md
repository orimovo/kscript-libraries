# Failures and log lines to Sentry, a web address or a file

`kscript/report` sends what you caught to Sentry or to an address of your own, through [`kscript/client`](../kscript-client/README.md).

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
| `report.sentry(dsn, environment:, release:)` | Sentry, or a server that speaks its protocol |
| `report.webhook(url, headers:)` | Gets `{"entries": [..]}` as JSON |
| `report.failure(err, where:, fields:)` | An entry of a caught error: its type, code and message, nothing else of it |
| `report.entry(message, level:, where:, fields:)` | A line to send: `debug`, `info`, `warn` or `error` |
| `target->send(entry)` | Waits for the answer. `ok`, `code`, `status`, `sent` |
| `target->sendAll(entries)` | At most 100. One request to a web address, one for each entry to Sentry |
| `target->start(entry)` | Does not wait, so a page answers at once. False when it was not sent |
| `entry->line()` | The entry as one line of JSON, with its time |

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
  "kscript/random": {"path": "kscript-random"},
  "kscript/service": {"path": "kscript-service"}
}
```

The operator lists the host in `kscript-services.json`, as for any call of `kscript/client`: `{"origins": ["https://o1.ingest.sentry.io"]}`.

## Rules

| About | Rule |
| --- | --- |
| Delivery | Never thrown, so a report cannot hide the failure it is about |
| Hidden values | Left out of `fields`. Other fields of an error are never sent |
| ⚠️ Secrets | A message that your code put a revealed secret into goes out as it is |
| A DSN | Anything else is `ReportError` with `code` `dsn`. The old secret part of a DSN is not sent |
| `start` | It is sent once. A script that ends right after may not send it: use `send` there |
| Sizes | A message is cut at 8,000 characters. A body over 1 MiB is `limit` |
| Uncaught failures | Only what you catch is sent. Wrap the call that can fail |

Check: `python3 -B tests/report.py /path/to/kscript /path/to/kscript-services`.
