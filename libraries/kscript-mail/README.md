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

HTML escaping is text-only, so a `{field}` that opens an attribute (`href="{url}"`) must be an `http(s):`, `mailto:` or relative target; anything else (`javascript:`, `data:`, `//host`) fails with `KS_THROW`. Subjects also refuse bidirectional control characters. An unknown placeholder, a missing field or a header-breaking newline fails with `KS_THROW` before anything is recorded or sent. To send it later, see [Send in the background](#send-in-the-background). A `view:` template waits for typed in-block methods. Tested in [mail-blocks.test.kscript](../../tests/mail-blocks.test.kscript).

## Submit a message

Configure one trusted origin, `https://api.sendgrid.com` or `https://api.eu.sendgrid.com`, in the [provider configuration](../kscript-client/README.md). Run the application with `--service /absolute/path/to/kscript-services`. Pass the API key as a [setting](../kscript-settings/README.md) that is `hidden string`: `note->send(App.mailKey, origin)`. Keep it out of scripts, logs, queued messages and command arguments.

```kscript
let result: mail.Delivery = note->send(apiKey, origin)
if result.accepted { echo "Accepted" }
```

`send` defaults to the global origin. It posts to `/v3/mail/send` and reports `accepted` only for HTTP 202. Final delivery is asynchronous. Other completed responses return `code == "http"` with their numeric status. A failed transfer has a null status and the client's failure code. The result omits response bodies and headers. The library never retries automatically. A timeout can leave the outcome unknown.

For disposable tests only, `http://127.0.0.1:PORT` with an explicit provider grant supports a local receiver and synthetic keys. The [integration test](../../tests/mail.py) exercises this path, the fake and the queue on the locked VM and standalone runtime. Run `python3 -B tests/mail.py /path/to/kscript /path/to/kscript-services`. No live provider or mailbox is involved.

## Attach files

```kscript
import "kscript/io" as io
import "kscript/mail" as mail

let note = mail.compose("shop@books.test", "ann@books.test", "Your invoice", "Hi Ann")
    ->attach("Invoice May.pdf", io.readBytes("invoice.pdf"))
echo note.attachments?.length
```

| Rule | Detail |
| --- | --- |
| Size | 716,800 bytes together, at most 8 files. A very long text leaves less room |
| Name | What the reader sees, up to 128 characters. No path, quote, control character or character that hides the ending |
| Type | From the end of the name: PDF, pictures, office files, text, csv, ics, zip, mp3, wav, mp4. Anything else is `application/octet-stream` |
| Where from | Any `bytes`: a file, [another server](../kscript-client/README.md#pictures-and-other-bytes), an [upload](../kscript-routes/README.md#files-in-a-form) with `->bytes()`, or text with `->toBytes()` |
| A mailable | `Welcome->message(to:, name:)->attach(…)->send(apiKey)` |
| A queue | ⚠️ `payload` and `prepare` refuse a mail with files, because a queue has room for 65,536 bytes. Store the name of the file, and attach it in the worker |

More than 524,288 bytes in one request need `kscript-services` 0.1.0-rc.20. For a larger file send a link.

## Send in the background

A request stores the mail in a [queue](../kscript-queue/README.md) and is done. A worker sends it, tries again when that fails and keeps the reason if it never works. Add `kscript/queue` to the manifest with `"service": true`.

```kscript
import "kscript/mail" as mail
import "kscript/queue" as queue

queue Letters {}
queue Outbox(retries: 5, backoff: 1m, deadLetter: Letters) {}

mail Welcome(from: "hello@books.test", subject: 'Welcome, {name}', text: 'Hi {name}') {
    to: email,
    name: string
}

let note = Welcome->message(to: "ann@books.test", name: "Ann")
let id = queue.send(note->prepare(Outbox, key: "welcome-42"))
echo "Stored mail {id}"
```

The worker is a program of its own, which has the API key and the origin.

```kscript fragment
for turn in 0..100 {
    let result = queue.work(Outbox, fn(text) => mail.sendQueued(text, apiKey, origin))
    if result.status == queue.Ended.idle => break
}
for item in Outbox->failures() { echo "{item.id}: {item.code} {item.message}" }
```

| Piece | Behaviour |
| --- | --- |
| `note->prepare(Outbox, delay:, key:)` | The mail as data for `queue.send`. A test can read it with `mail.restore(ready.payload)`. With a `key`, storing it again while it waits adds nothing |
| `mail.sendQueued(text, apiKey, origin)` | One try. `code` is `http` with the status as `message`, a failure code of the [client](../kscript-client/README.md), or `rejected` for text that is no mail |
| `Outbox->rerunAll()` | Sends the [failed mails](../kscript-queue/README.md#failed-jobs-and-why) again |
| Sent twice | Possible when a worker dies after the mail service accepted it, or when a timeout hides the answer |
| What is stored | The addresses and the text, in plain form, up to 65,536 bytes. Restrict access to the queue. Never the key |
| Upgrade | ⚠️ Mails over 8,192 characters use a second format, `mail-v2`. Update the workers before the programs that queue |

`note->payload()` and `mail.restore(job.payload)` still work for a worker loop of your own, up to 8,192 characters. See the [worker example](../../tests/mail-send.test.kscript) and the [background test](../../tests/mail-queue.test.kscript).

This package covers single-recipient messages over HTTP. SMTP, CC, BCC, pictures inside the text and mail template discovery remain outside this API.
