# kscript/alert

Sends errors and log lines to Sentry or a web address, over [kscript/client](../kscript-client/README.md).

```text
import "kscript/alert" as alert
import "kscript/settings" as settings

// ERRORS_TO=https://... in .env, which stays out of Git.
settings App { errorsTo: string }

try { checkout() } catch err {
    let sent = alert.webhook(App.errorsTo, err, where: "checkout")
    throw
}
```

In a test, `client.fake([client.reply(url)])` answers in place of the address and `client.sent()` shows what went out.

| Call | Sends |
| --- | --- |
| `webhook(url, err, where:, fields:, message:)` | A caught error as JSON |
| `line(url, level, message, fields)` | A log line as JSON |
| `sentry(dsn, err, where:, fields:, message:)` | A caught error to Sentry |
| `sentryLine(dsn, level, message, fields)` | A log line to Sentry |
| `fn f(..)->watched(url, where)`, with `import "kscript/alert" as alert { watched }` | Every failure of `f` that can be caught, then passes it on |

| About | Rule |
| --- | --- |
| Result | True when the address answered 2xx. A call gives false rather than fail, so the first error is not hidden. A hidden message passed to `line` stops with `KS_HIDDEN` |
| Time | One request with at most 2 s. The caller waits for it |
| What goes out | The type, code and message of the error, `where` and your `fields`. Fields marked `hidden` are left out, as with `toJson` |
| Personal data | An error's message can quote what a visitor typed, and it leaves your server. Use `message: false` where it may (`type` and `code` are still sent), and never put a secret into a message |
| `fields: {err: err}` | Sends every field of the error that is not hidden. Name the ones you mean |
| Repeats | Nothing groups or limits them. Do not use `watched` on a route that anyone can call |
| Sentry address | `https://KEY@HOST/PROJECT`. A self-hosted Sentry under a path is refused |
| Grants | The same as `kscript/client`: `--service` and the network address. Without them the program stops with `KS_GRANT`, which no `catch` takes |
| Not sent | Failures that cannot be caught, and lines written with [kscript/log](../kscript-log/README.md), which go to standard error or `--log-file` |

For mail, `kscript/mail` has `report(err)`, which also groups repeats. For a file, `io.appendText`.
