# KScript tests

Use `kscript lib add kscript/test` in an application, then create `math.test.kscript`.

```kscript
import "kscript/test" as test
fn testDiscount() {
    test.equal(19 + 23, 42)
    test.near(3.14159, 3.14, 0.01)
}
```

`kscript test` searches the current directory recursively. You can pass a directory or one file. Functions named `testX` without parameters run separately with fresh VM state. Top-level statements run before each case. A script with only top-level assertions counts as one case. The JSON report includes failures, and the process returns a nonzero status when any test fails or discovery finds no cases. There are no implicit host grants.

## Checks

| Write | It fails unless |
| --- | --- |
| `test.equal(a, b)`, `test.different(a, b)`, `test.near(a, b, tolerance)` | The values are so |
| `test.contains(text, part)`, `test.startsWith(text, start)`, `test.endsWith(text, end)` | The text is so |
| `test.matches(text, /[a-z]-[0-9]/)` | The pattern is in the text. `^` and `$` make it the whole text |
| `test.length(list, 2)`, `test.has(list, item)` | The list is so |
| `test.fails(fn() => save(order), "NotFound")` | The function throws that type. A fatal failure, such as `KS_TYPE`, still ends the test |

## Setup, tables and skipping

⚠️ From KScript 0.18.0.

```text
fn beforeEach(): Shop => Shop(name: "Corner")

/// An empty basket costs nothing.
fn testTotal(shop: Shop) { test.equal(shop.total(), 0) }

fn trims(): list<Trim> => [Trim(name: "leading spaces", input: "  a", want: "a")]

@cases(trims)
fn testTrims(row: Trim) { test.equal(row.input->trim(), row.want) }

fn testMail() {
    test.skip("needs mail")
}
```

| Write | It does |
| --- | --- |
| `fn beforeEach()` | Runs before every test. A test with one parameter gets what it gives |
| `@cases(trims)` | One test for each row, named `testTrims[leading spaces]` from the row's `name` |
| `/// sentence` | The report shows it, and `--filter` finds it |
| `test.skip("why")` | The test counts as skipped, not as passed |
| `@only` | Only the marked tests run. `--env ci` and `--locked` refuse it |

## Scripts, output and budgets

⚠️ From KScript 0.18.0.

```text
fn testReport() {
    let ran = test.run("report.kscript", input: "Ann\n", args: ["--weekly"])
    test.equal(ran.code, 0)
    test.contains(ran.output, "Ann")
}

fn testSources() { test.equal(test.check("report.kscript"), []) }

fn testBanner() { test.equal(test.output(banner), "KScript\n") }

fn testQuick() { test.within(fn() => load(), steps: 10000, memory: 1000000) }
```

| Write | It does |
| --- | --- |
| `test.run(file, input:, args:)` | Gives `code`, `output` and `errors`. Stops after 60 s, and at 1 MiB of output |
| `test.check(file)` | Gives each mistake with `code`, `message`, `file` and `line` |
| `test.output(fn)` | Gives what `echo` printed in the function |
| `test.within(fn, steps:, memory:)` | Fails above the steps, stops above the bytes. No seconds, so it is the same on every machine |

The script gets the flags of the test run (`--read`, `--service` and so on) and no other. Lock it first, as for `kscript FILE`: `kscript lock report.kscript`. Only the application may call `run` and `check`.

See [assertions](src/index.kscript) and the [package tests](src/assertions.test.kscript). Test code uses the ordinary module and lock rules, with the test file's directory as its application root.

The built-in `assert(condition)` is available only in `.test.kscript` files. The helpers above throw `TestFailure` with a description of the failed comparison. From KScript 0.17.0 the report also shows the expected and the actual value, each cut after 2,000 characters.

A `hidden` or `private` value is shown as `<hidden>`. ⚠️ Any other text is shown, also a secret that you read from the environment as plain text. Give it the type `hidden string`.

To ask your app for a page in a test, use [kscript/test-app](../kscript-test-app/README.md).

## Mock, fake and serve

| Call | Does |
| --- | --- |
| `test.replace(target, with)`, `test.calls(target)` | Run `with` in place of a function of your application for one case, and read its arguments |
| `test.listen`, `test.mailServer`, `test.heard`, `test.server` | A listener, a mail server and your served site on the `--listen` address of the run |
| `test.build`, `test.exec`, `test.cli` | Build a script, run the program, run a command of KScript |

[The testing guide](https://github.com/orimovo/kscript-lang/blob/main/docs/testing.md) has the rules. These need a compiler release newer than 0.18.0.

## Sockets

`test.socket` talks to a socket route of the site that `test.server` started. It takes a path, never an address.

```kscript fragment
let at = test.server("site.kscript")
let chat = test.socket("/chat")
test.send(chat, "hello")
test.equal(test.receive(chat)?.text, "hello back")
test.close(chat)
```

A refused socket has no `id`, and `status` says what the site answered. `send`, `receive` and `close` on it fail and say so. A `send` on a closed socket fails too, with the KScript release after 0.25.0. `receive` gives null when nothing came within `within`, 5 s unless you say.
