# Division in a condition

`Book->where(.sold / .stock > 0.5)` works with a compiler that knows it: the tree holds `{div: [..]}`. `kscript/orm` 0.1.0-rc.46 casts the left side to a float and reads a divisor of zero as no value. Test: `tests/storage-divided.test.kscript`, skipped on 0.20.0.
