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

See [assertions](src/index.kscript) and the [package tests](src/assertions.test.kscript). Test code uses the ordinary module and lock rules, with the test file's directory as its application root.

The built-in `assert(condition)` is available only in `.test.kscript` files. The helpers above throw `TestFailure` with a description of the failed comparison. From KScript 0.17.0 the report also shows the expected and the actual value, each cut after 2,000 characters.

A `hidden` or `private` value is shown as `<hidden>`. ⚠️ Any other text is shown, also a secret that you read from the environment as plain text. Give it the type `hidden string`.

To ask your app for a page in a test, use [kscript/test-app](../kscript-test-app/README.md).
