# kscript/log

One line on standard error for each thing worth knowing, in [pure KScript](src/index.kscript).

```kscript
import "kscript/log" as log

log.info("book saved", {id: 4, took: 12ms})

let db = log.named("db")->with({table: "books"})
db->warn("slow query", {took: 2s})
```

At a terminal it is text, with the time in UTC:

```text
09:12:03Z INFO  book saved id=4 took=12ms
09:12:03Z WARN  [db] slow query table=books took=2s
```

Everywhere else each line is one JSON object, for whatever collects it:

```json
{"time":"2026-12-24T09:12:03.121Z","level":"warn","message":"slow query","logger":"db","table":"books","took":"2s"}
```

| Call | Does |
| --- | --- |
| `debug`, `info`, `warn`, `error` | Writes a message, with fields when you give some |
| `named(name)` | A logger whose lines have this name |
| `with(fields)` | A logger whose lines have these fields. A line can replace one |
| `logger->info(..)`, `logger->named(..)`, `logger->with(..)` | The same on a logger |
| `enabled(level)` | Whether such a line is written. Ask before work that only the line needs |
| `entries()` | In a test: what it logged |

## Choose what you see

| Option of `run`, `serve` and a built program | Values |
| --- | --- |
| `--log-level` | `debug`, `info`, `warn`, `error`. `info` when left out |
| `--log-format` | `text` or `json`. When left out: text at a terminal, JSON otherwise |

A request that fails is logged by the server itself, as `request failed` with the logger `http`, its error and the line where it failed.

## Rules

| About | Rule |
| --- | --- |
| Rights | None. A package that logs needs none either |
| Hidden value | Written as `<hidden>`, also inside a list or a struct |
| Line ends and control characters | Escaped, so no value can start a line of its own or move the cursor |
| Fields `time`, `level`, `message`, `logger`, `cut` | They are the logger's own. Yours gets an underscore after its name: `{message: err.message}` is written as `message_` |
| A log line | Never stops the program |
| Length | At most 16 KiB. A longer line ends early with `"cut":true` |
| Message | Keep it the same each time, and put what changes in the fields |

## In a test

```kscript
import "kscript/log" as log

fn save(id: int) { log.info("book saved", {id: id}) }

fn testSaveIsLogged() {
    save(4)
    let line = log.entries()[0]
    assert(line.message == "book saved" and line.fields == {id: 4})
}
```

A test prints none of its lines. `entries()` has them all, whatever the level. Outside `kscript test` it is `KS_TEST_ONLY`.
