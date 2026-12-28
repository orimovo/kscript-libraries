# A condition works its left side out

Parity row 09-045. `where(..)` takes `->lower()`, `->trim()`, `??`, `+`, `-`
and `*` on the left of a test. The compiler gives them as a `calc` tree and
`kscript/orm` turns it into SQL with every value bound. An older `kscript/orm`
finds no field in such a node and stops.

`->trim()` takes away the same characters as in the language. `->lower()` folds
A to Z only, as `ignoreCase` does, because SQLite folds no other letter.
Division and regular expressions are not part of this.

`tests/storage-worked.test.kscript` gives the same rows on SQLite, PostgreSQL,
MySQL and MariaDB. It needs the KScript release that has the syntax.
