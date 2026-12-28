# A condition compares two fields

`Book->where(.sold > .stock)`. The compiler checks that both fields hold the same kind of value and gives `kscript/orm` `{field, op, other}`. It needs the compiler of the branch `feat/k7-data` or a release after 0.18.0; `tests/storage-compared.test.kscript` is skipped on an older one.

Not yet in a condition: arithmetic, `??`, `->lower()`, `->trim()` and a regular expression.
