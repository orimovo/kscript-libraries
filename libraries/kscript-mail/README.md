# kscript/mail

Write a mail, send it now or from a queue, and look at it in a test. The program says what the mail is. The [provider](../../services/README.md#send-mail) knows the mail server, the password and who may be the sender.

```kscript
import "kscript/mail" as mail

let sent = mail.compose(to: "joan@shop.test", subject: "Welcome", text: "Hi Joan")->send()
if not sent.accepted { echo sent.code }
```

| `mail.default` in the provider's settings | What `send` does | `sent.via` |
| --- | --- | --- |
| `log`, or no settings | Prints who, the subject and 2,000 characters of the text on standard error | `log` |
| `fake` | Keeps the mail for the test | `fake` |
| The name of a mailer, such as `shop` | Sends it | `shop` |

⚠️ A queued mail is stored, so `queue` refuses a mailable with a `hidden` or `private set` field. `message` and `send` take it, and printing a hidden value in a template stays refused.

## People and files

```kscript
import "kscript/mail" as mail

let sent = mail.compose(to: "ann@shop.test", name: "Ann", subject: "Your invoice", html: "<p>Thank you, Ann.</p>")
    ->from("billing@shop.test", name: "The Shop")
    ->cc("bo@shop.test", name: "Bo")
    ->bcc("archive@shop.test")
    ->replyTo("help@shop.test")
    ->attach("may.csv", "Tea;4.00"->toBytes())
    ->send(mailer: "bulk", timeout: 10s)
echo sent.accepted
```

| Part | Rule |
| --- | --- |
| `text`, `html` | One is enough. From HTML alone the provider makes the text, for a very long one its first 100 KiB. A long newsletter goes whole, up to the size below. Escape what people typed, or use a [`mail` block](#a-mail-with-a-name) |
| `from` | Optional when the settings name a sender. Any other sender must be in `mail.allowFrom` |
| `to`, `cc`, `bcc` | 50 people together. The same address twice counts once. Nobody sees `bcc` |
| `attach(name, data)` | 8 files, 716,800 bytes together: `io.readBytes("may.pdf")` from [kscript/io](../kscript-io/README.md), or text with `->toBytes()`. The end of the name gives the type. ⚠️ For a larger file, send a link |
| Whole mail | 1,000,000 bytes, with files as base64 |

A mail that breaks a rule throws `MailError` before anything is sent. A server that says no does not throw:

| `sent.code` | Meaning |
| --- | --- |
| Empty | Accepted. That does not say that it arrived |
| `refused` | The server said no, with its number in `sent.status`. Nobody got it, also when it refused one reader |
| `mailer`, `sender` | The settings have no such mailer, or do not allow this sender |
| `limit`, `busy` | More than `mail.maxPerMinute`, or eight sends at once. Try later |
| `tls`, `auth`, `network` | No safe connection, a wrong password, or no server. Nothing was sent |
| `timeout` | Nothing was sent in time |
| `unknown` | The connection ended after the mail and before the answer. ⚠️ It can have been sent |

## A mail with a name

Fields fill the `{field}` places of single-quoted templates. A missing or mistyped field is a compile error.

```kscript
import "kscript/mail" as mail

mail Welcome(subject: 'Welcome, {name}', html: '<p>Hi {name}, <a href="{link}">start here</a>.</p>') {
    to: email,
    name: string,
    link: string
}

echo Welcome->send(to: "ann@shop.test", name: "Ann", link: "https://shop.test/start").accepted
echo Welcome->message(to: "bo@shop.test", name: "Bo <b>", link: "/start").html
```

| Call | Result |
| --- | --- |
| `Welcome->send(…)` | Sends it, with `mailer:` and `timeout:` as above |
| `Welcome->queue(…, on: Outbox)` | Stores it for a [worker](#from-a-queue) |
| `Welcome->message(…)` | The mail itself, to add people or files |

Values are escaped in `html`. A value that starts an attribute, such as `href="{link}"`, must be an `http(s):`, `mailto:` or relative target.

## From a queue

A page stores the mail and is done. A worker sends it, tries again when that fails and keeps the reason. This needs [kscript/queue](../kscript-queue/README.md) and `jobs` in the provider's settings.

```kscript
import "kscript/mail" as mail
import "kscript/queue" as queue

queue Letters {}
queue Outbox(retries: 5, backoff: 1m, deadLetter: Letters) {}

let note = mail.compose(to: "ann@shop.test", subject: "Your order", text: "Thank you, Ann.")
echo note->queue(on: Outbox, key: "order-42")

// In the worker, a program of its own.
let result = queue.work(Outbox, fn(job) => mail.deliver(job), maxIdlePolls: 1)
echo result.status
```

| Question | Answer |
| --- | --- |
| Where is the mail? | In the provider's `state` file, with its files. The queue has only its name, so the payload stays small |
| How long? | Until it was sent, or `mail.keepDays` (7). A job for an older one fails with `gone` |
| With a `key`? | The same mail again adds nothing while the first waits |
| Can it come twice? | Only when the connection ended before the answer, or the worker or provider died while it was sending |
| Failed? | [`Outbox->failures()`](../kscript-queue/README.md#failed-jobs-and-why) has the code and the server's number. `Outbox->rerunAll()` tries again |
| Workers on several servers? | ⚠️ Not yet. The worker needs the same `state` file |

A [job](../kscript-job/README.md) can also call `Welcome->send(…)` in its `handle`.

## In a test

```kscript
import "kscript/mail" as mail

mail.fake()
let sent = mail.compose(to: "ann@shop.test", subject: "Hi", text: "Hi Ann")->send()
assert(mail.hasSent("ann@shop.test"))
assert(mail.sent()[0].subject == "Hi" and mail.queued().length == 0)
```

`mail.fake()` starts over with no mail. It also catches what a site sends that uses the same provider. It throws where real mail is sent, so a test cannot run there by mistake.

## Failures by mail

```kscript
import "kscript/mail" as mail { reported }

fn checkout(order: int): string->reported("checkout") {
    if order < 1 => throw Payment "No such order"
    return "Paid"
}
echo checkout(7)
```

`->reported()` mails a failure of the function and passes it on. `mail.report(err, where: "checkout")` does the same for an error that you caught. Only the settings say who gets it (`mail.errors`). The first failure is mailed at once. Later ones share one mail for each period, and the same one is only counted. Hidden values stay out.

## Set it up

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/mail": {"path": "kscript-mail", "service": true},
    "kscript/service": {"path": "kscript-service"},
    "kscript/terminal": {"path": "kscript-terminal"}
  }
}
```

Run the program with `--service /absolute/path/to/kscript-services`. The [provider's settings](../../services/README.md#send-mail) list every option and an example for a local inbox.

Not here: pictures inside the HTML (`cid:`), DKIM, sign-in with OAuth, and news about delivery. Tests: [mail.py](../../tests/mail.py), [mail_modes.py](../../tests/mail_modes.py) and [mail_smtp.py](../../tests/mail_smtp.py).
