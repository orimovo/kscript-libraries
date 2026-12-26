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

See [assertions](src/index.kscript) and the [package tests](src/assertions.test.kscript). Test code uses the ordinary module and lock rules, with the test file's directory as its application root.

The built-in `assert(condition)` is available only in `.test.kscript` files. The helpers above throw `TestFailure` with a description of the failed comparison. From KScript 0.17.0 the report also shows the expected and the actual value, each cut after 2,000 characters.

A `hidden` or `private` value is shown as `<hidden>`. ⚠️ Any other text is shown, also a secret that you read from the environment as plain text. Give it the type `hidden string`.

To ask your app for a page in a test, use [kscript/test-app](../kscript-test-app/README.md).
