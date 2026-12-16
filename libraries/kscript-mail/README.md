# kscript/mail

Compose a message for one recipient, inspect it in a test, queue it, or submit it through the [SendGrid v3 Mail Send API](https://www.twilio.com/docs/sendgrid/api-reference/mail-send/mail-send).

## Try the fake

Copy each package below into your application and save this `kscript.json`. The application explicitly delegates service access to both the mail package and [HTTP client](../kscript-client/README.md). The fake runs without a runtime `--service` grant.

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/mail": {"path": "kscript-mail", "service": true},
    "kscript/client": {"path": "kscript-client", "service": true},
    "kscript/csv": {"path": "kscript-csv"},
    "kscript/http": {"path": "kscript-http"},
    "kscript/json": {"path": "kscript-json"},
    "kscript/service": {"path": "kscript-service"}
  }
}
```

Save this as `main.kscript`. Run `kscript lock main.kscript`, review the lock, then run `kscript run main.kscript --locked`.

```kscript
import "kscript/mail" as mail

let note: mail.Message = mail.compose("hello@example.test", "jo@example.test", "Welcome", "Hi Jo")
let outbox = mail.fake()->record(note, queued: true)
assert(outbox->hasSent("jo@example.test"))
assert(outbox.sent == [note] and outbox.queued == [note])
assert(mail.restore(note->payload()) == note)
```

`compose` takes native ASCII `email` values for `from`, `to` and optional `replyTo`. Provide a nonblank single-line subject up to 256 characters and a nonblank plain-text body. Optional `html` adds a second body. Render and escape untrusted values in HTML before composing. Both bodies together may contain up to 65,536 characters and cannot contain NUL. Invalid records fail before recording, queuing or sending.

`fake()` creates an empty outbox. `record` returns a new outbox with the message in `sent`, and also in `queued` if requested. A fake does not intercept calls to `send`. Keep tests on the explicit fake path.

## Submit a message

Configure one trusted origin, `https://api.sendgrid.com` or `https://api.eu.sendgrid.com`, in the [provider configuration](../kscript-client/README.md). Run the application with `--service /absolute/path/to/kscript-services`. Pass the API key from protected runtime configuration. Keep it out of scripts, logs, queued messages and command arguments.

```kscript
let result: mail.Delivery = note->send(apiKey, origin)
if result.accepted { echo "Accepted" }
```

`send` defaults to the global origin. It posts to `/v3/mail/send` and reports `accepted` only for HTTP 202. Final delivery is asynchronous. Other completed responses return `code == "http"` with their numeric status. A failed transfer has a null status and the client's failure code. The result omits response bodies and headers. The library never retries automatically. A timeout can leave the outcome unknown.

For disposable tests only, `http://127.0.0.1:PORT` with an explicit provider grant supports a local receiver and synthetic keys. The [integration test](../../tests/mail.py) exercises this path, the fake and the queue on the locked VM and standalone runtime. Run `python3 -B tests/mail.py /path/to/kscript /path/to/kscript-services`. No live provider or mailbox is involved.

## Queue a message

Use [kscript/queue](../kscript-queue/README.md) to enqueue `note->payload()`. The versioned payload is one canonical [CSV row](../kscript-csv/README.md) with an 8,192-character encoded limit. It includes the addresses and message in plain text. Restrict access to the queue. The worker calls `mail.restore(job.payload)`, provides its own transport configuration and acknowledges only after acceptance. Plan for duplicate delivery after a crash. See the [worker example](../../tests/mail-send.kscript).

This package covers single-recipient messages over HTTP. SMTP, CC, BCC, file attachments and mail template discovery remain outside this API.
