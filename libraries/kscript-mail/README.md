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
echo outbox->hasSent("jo@example.test")
echo outbox.sent == [note] and outbox.queued == [note]
echo mail.restore(note->payload()) // note
```

`compose` takes native ASCII `email` values for `from`, `to` and optional `replyTo`. Provide a nonblank single-line subject up to 256 characters and a nonblank plain-text body. Optional `html` adds a second body. Render and escape untrusted values in HTML before composing. Both bodies together may contain up to 65,536 characters and cannot contain NUL. Invalid records fail before recording, queuing or sending.

`fake()` creates an empty outbox. `record` returns a new outbox with the message in `sent`, and also in `queued` if requested. A fake does not intercept calls to `send`. Keep tests on the explicit fake path.

## Declare a mailable

A `mail` block declares a typed message. Fields fill the `{field}` placeholders of single-quoted templates. `to` is required and must be an `email`. Values are escaped in `html` only.

```kscript
import "kscript/mail" as mail

mail Welcome(from: "hello@books.test", subject: 'Welcome, {name}', text: 'Hi {name}, thanks for joining.', html: '<p>Hi {name}</p>') {
    to: email,
    name: string
}

let note = Welcome->message(to: "ann@books.test", name: "Ann <b>")
let outbox = Welcome->capture(mail.fake(), to: "bo@books.test", name: "Bo")
echo note.html
echo outbox->hasSent("bo@books.test")
```

| Call | Result |
| --- | --- |
| `Welcome->message(to:, name:)` | A checked `Message`. A bad email is `KS_EMAIL`, a wrong type `KS_TYPE`, an unknown label `KS_LABEL` |
| `Welcome->capture(fake, …)` | Records it in a fake, with `queued: true` for the queued list |
| `Welcome->deliver(…, apiKey, origin)` | Builds and submits it as `send` does |

HTML escaping is text-only, so a `{field}` that opens an attribute (`href="{url}"`) must be an `http(s):`, `mailto:` or relative target; anything else (`javascript:`, `data:`, `//host`) fails with `KS_THROW`. Subjects also refuse bidirectional control characters. An unknown placeholder, a missing field or a header-breaking newline fails with `KS_THROW` before anything is recorded or sent. To queue a mail, dispatch a [job](../kscript-job/README.md) whose handler calls `Welcome->deliver`. Keep the API key with the worker, never in the job. A `view:` template and `->queue()` wait for typed in-block methods. Tested in [mail-blocks.test.kscript](../../tests/mail-blocks.test.kscript).

## Submit a message

Configure one trusted origin, `https://api.sendgrid.com` or `https://api.eu.sendgrid.com`, in the [provider configuration](../kscript-client/README.md). Run the application with `--service /absolute/path/to/kscript-services`. Pass the API key from protected runtime configuration. Keep it out of scripts, logs, queued messages and command arguments.

```kscript
let result: mail.Delivery = note->send(apiKey, origin)
if result.accepted { echo "Accepted" }
```

`send` defaults to the global origin. It posts to `/v3/mail/send` and reports `accepted` only for HTTP 202. Final delivery is asynchronous. Other completed responses return `code == "http"` with their numeric status. A failed transfer has a null status and the client's failure code. The result omits response bodies and headers. The library never retries automatically. A timeout can leave the outcome unknown.

For disposable tests only, `http://127.0.0.1:PORT` with an explicit provider grant supports a local receiver and synthetic keys. The [integration test](../../tests/mail.py) exercises this path, the fake and the queue on the locked VM and standalone runtime. Run `python3 -B tests/mail.py /path/to/kscript /path/to/kscript-services`. No live provider or mailbox is involved.

## Queue a message

Use [kscript/queue](../kscript-queue/README.md) to enqueue `note->payload()`. The versioned payload is one canonical [CSV row](../kscript-csv/README.md) with an 8,192-character encoded limit. It includes the addresses and message in plain text. Restrict access to the queue. The worker calls `mail.restore(job.payload)`, provides its own transport configuration and acknowledges only after acceptance. Plan for duplicate delivery after a crash. See the [worker example](../../tests/mail-send.test.kscript).

This package covers single-recipient messages over HTTP. SMTP, CC, BCC, file attachments and mail template discovery remain outside this API.
