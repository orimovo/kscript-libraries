# kscript/ai

Ask a language model, get checked values back, and let it call your functions. The program says what to ask. The [provider](../../services/README.md#ask-a-model) knows the server, the key and which models are allowed.

```kscript
import "kscript/ai" as ai

let reply = ai.ask("Name three rivers of France", system: "Answer in one line")
echo reply.text
```

| Argument of `ask` | Meaning |
| --- | --- |
| `system` | How the model should behave |
| `messages` | What was said before: `[ai.user("Hi"), ai.assistant("Hello")]` |
| `using: "fast"` | Another entry of the settings |
| `model` | Another model that the entry allows |
| `maxTokens` | The longest answer. Default 16,000, or what the entry allows |
| `timeout` | 1s to 15m for each answer. Default 2m |
| `retries` | 0 to 5 more tries when the server is busy or the connection breaks. Default 2 |
| `tools`, `maxSteps` | [Functions that the model may call](#let-it-call-your-functions) |
| `partial` | Return an answer that was cut off instead of throwing |

A question has up to 1,024 messages and 900,000 bytes, and an answer up to 1,000,000 bytes. `reply` has `text`, `stop`, `model`, `inputTokens`, `outputTokens`, `requestId` and `attempts`.

⚠️ An answer is text from outside. Never use it as HTML, a command or SQL without a check.

## Get values back

```kscript
import "kscript/ai" as ai

enum Category { bug, wish, question }
type Urgency with [int] { min: 1, max: 5 }

ai Ticket(about: "A report of a customer") {
    category: Category
    urgency: Urgency
    summary: string
    order: int?
}

let ticket = Ticket->answer("The shop page has been blank since noon!")
if ticket.category == Category.bug and ticket.urgency > 3 { echo ticket.summary }
```

Every field is there and has its type, or `answer` throws. The model gets one more try when a value is wrong.

| Field | Allowed |
| --- | --- |
| Values | `string`, `int`, `float`, `bool`, enums, your own `with [string]` and `with [int]` types |
| Text of a type | `email`, `uuid`, `slug`, `handle`, `duration`, `money`, `semver`, `ip` (version 4), and `port` |
| Lists | `list<string>` and lists of the types above |
| Another block | `ai Order(parts: [Line]) { lines: list<Line> }`. ⚠️ With a list of blocks, `parts` has only that one |
| Nothing | `?`, as in `order: int?` |
| Not allowed | `map`, `any`, defaults, lists of an enum or of your own type, more than 32 fields. ⚠️ `hidden`, and `private set` from the KScript that tells the library: the answer is a value of your block. The program stops at the declaration, not at `check` |

`answer` takes the same arguments as `ask`, except `partial`.

## Let it call your functions

```kscript
import "kscript/ai" as ai

ai OrderStatus(about: "Looks up one order of this shop") {
    id: int
    fn run(input: OrderStatus): string {
        if input.id > 100 => throw Missing "There is no such order"
        return {id: input.id, status: "sent"}->toJson()
    }
}

echo ai.ask("Where is order 42?", tools: [OrderStatus]).text
```

- `run` gets checked values. A wrong input never reaches it, and the model hears why.
- What it returns or throws goes to the model, so throw nothing secret.
- After `maxSteps` rounds of calls (8, up to 32) `ask` throws `steps`.
- ⚠️ The model decides when to call. Check in `run` what this person may see or do.

## In a page

A page has five seconds. Ask in one request and read the answer in a later one, in any worker.

```kscript fragment
import "kscript/ai" as ai
import "kscript/routes" as routes

fn ask(): string => ai.start("Write a story about a lighthouse", timeout: 5m)
fn read(task: ai.Task): string => ai.result(task)?.text ?? "Not yet"

routes {
    post("/story", ask)
    get("/story/:task", read)
}
```

| Call | Result |
| --- | --- |
| `ai.start(…)` | An `ai.Task` of 64 characters. ⚠️ Whoever has it can read the answer |
| `ai.result(task)` | The reply, or null while the model is busy. Give it the same `tools` again |
| `ai.start(…, shape: Ticket)` | Asks for a `Ticket`. Read it with `Ticket->answerTo(task)` |
| `ai.cancel(task)` | Stops it and forgets it |

An answer stays for a day. When the program that asked ends too soon, the next one that looks asks again, up to three times. So a tool can run twice.

## When there is no answer

```kscript
import "kscript/ai" as ai

try {
    echo ai.ask("Tell me everything about tea", maxTokens: 500).text
} catch ai.AiError as err {
    if err.code == "length" { echo "{err.partial} …" }
    else { echo "{err.code} after {err.attempts} tries: {err.message}" }
}
```

| `err.code` | Meaning | Tried again |
| --- | --- | --- |
| `rateLimit`, `overloaded`, `server`, `timeout` | The server is busy or failed | Yes |
| `network` | No connection, or it broke | Yes |
| `length` | Cut off by `maxTokens`. The text so far is in `err.partial` | No |
| `refused` | The model did not want to | No |
| `shape`, `schema` | A value was wrong twice. The message names the field | Once |
| `input`, `tooLarge` | The question is wrong or too large | No |
| `auth`, `permission`, `billing`, `spendLimit`, `notFound` | The key, the account or the model | No |
| `denied`, `notConfigured`, `configuration` | The provider's settings | No |
| `steps`, `busy`, `gone`, `lost`, `stop`, `protocol`, `full` | Too many tool calls, eight questions at once, a task that is not known or older than a day, three broken starts, an unknown ending, an unknown answer, no room | No |

`err.status` and `err.requestId` are those of the server. `rateLimit` also comes when `ai.maxPerMinute` is reached. The time in `timeout` covers all tries of one question. After a tool was called, the next round has the whole time again.

## In a test

```kscript
import "kscript/ai" as ai

ai Ticket { summary: string }

ai.fake([{summary: "The page is blank"}, "Tea", ai.says("Coffee", when: "morning"), ai.fails("overloaded")])
assert(Ticket->answer("It is broken").summary == "The page is blank")
assert(ai.ask("What to drink in the morning?").text == "Coffee")
assert(ai.ask("What to drink?").text == "Tea")
assert(ai.asked()[1].messages[0].content == "What to drink in the morning?")
```

| Answer in the list | Meaning |
| --- | --- |
| `"text"` or `{field: value}` | Text, or the fields of a block. Each is used once, in order |
| `ai.says(text, when: "tea")`, `ai.gives(fields, when: "tea")` | First for a question with that word |
| `ai.says(text, stop: length)` | An answer that was cut off |
| `ai.calls(OrderStatus, {id: 42})` | The model calls a tool |
| `ai.fails("overloaded")` | A failure |

When an answer has to be worked out, give it from a function. `ai.answers` is asked before every question of the test:

```kscript
import "kscript/ai" as ai
import "kscript/test" as test

fn testEveryQuestion() {
    ai.fake([])
    test.replace(ai.answers, fn(asked: ai.Asked): any => "About {asked.messages->last()?.content}")
    assert(ai.ask("tea").text == "About tea")
    assert(test.calls(ai.answers).length == 1)
}
```

It returns what one place in the list takes, or null to leave the question to the list. After a tool ran it is asked again, with what the tools returned as the messages. It answers for the program of the test only, not for a site or a job beside it. This needs a KScript newer than 0.19.0, a `kscript/test` that has `replace`, and `kscript-services` 0.1.0-rc.55.

`ai.fake` also answers for pages and jobs that use the same provider. It works without `ai` in the settings or with `"default": "fake"`, and throws `real` where a real model is set up.

## Set it up

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/ai": {"path": "kscript-ai", "service": true},
    "kscript/service": {"path": "kscript-service"}
  }
}
```

Run the program with `--service /absolute/path/to/kscript-services`. The [provider's settings](../../services/README.md#ask-a-model) have an example for Claude, for a local model and for other servers.

Not here: text that appears word by word, pictures and files, batches. Tests: [ai.py](../../tests/ai.py), [ai_slow.py](../../tests/ai_slow.py), [ai_errors.py](../../tests/ai_errors.py) and [ai_config.py](../../tests/ai_config.py).
