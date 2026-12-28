# kscript/alert

Sends errors and log lines to Sentry or a web address, over [kscript/client](../kscript-client/README.md).

```kscript
import "kscript/alert" as alert
import "kscript/client" as client

fn testFailureIsSent() {
    let hook = "https://hooks.example.com/errors"
    client.fake([client.reply(hook)])
    try { throw "out of stock" } catch err { assert(alert.webhook(hook, err, where: "checkout")) }
    assert(client.sent()[0].body->parseJson().where == "checkout")
}
```

| Call | Sends |
| --- | --- |
| `webhook(url, err, where:, fields:)` | A caught error as JSON |
| `line(url, level, message, fields)` | A log line as JSON |
| `sentry(dsn, err, where:, fields:)` | A caught error to Sentry |
| `sentryLine(dsn, level, message, fields)` | A log line to Sentry |
| `fn f(..)->watched(url, where)`, with `import "kscript/alert" as alert { watched }` | Every failure of `f` that can be caught, then passes it on |

| About | Rule |
| --- | --- |
| Result | True when the address answered 2xx. No call throws, so the first failure is never hidden |
| Time | One request with at most 2 s. The caller waits for it |
| What goes out | The type, code and message of the error, `where` and your `fields`. Fields marked `hidden` are left out, as with `toJson`. Do not put a secret into a message |
| Grants | The same as `kscript/client`: `--service` and the network address |
| Not sent | Failures that cannot be caught, and lines written with [kscript/log](../kscript-log/README.md), which go to standard error or `--log-file` |

For mail, `kscript/mail` has `report(err)`, which also groups repeats. For a file, `io.appendText`.
