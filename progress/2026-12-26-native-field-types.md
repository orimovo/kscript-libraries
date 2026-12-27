# Money, addresses and the other native types as model fields (09-007)

`kscript/orm` 0.1.0-rc.38 takes `money`, `handle`, `ip`, `cidr`, `mac`, `semver`, `hex`, `port` and `duration` as field types, and in `list<...>` fields. No compiler change.

| Type | Kept as |
| --- | --- |
| `money` | `name` (smallest unit, BIGINT) and `name_currency` (TEXT) |
| `duration`, `port` | BIGINT |
| the others | TEXT in their standard form |

| Refusal (`ModelError`) | Code |
| --- | --- |
| Order or total over two currencies | `currencies` |
| `orderBy`, `min`, `max` of `ip`, `cidr`, `semver` | `no_order` |
| `distinct`, `countBy`, `ask`, unique `pick` of money | `money_field` |
| `money(unique)`, money as key, `name_currency` already a field | `money_unique`, `model_key`, `money_column` |

Check: `python3 -B tests/storage.py KSCRIPT KSCRIPT-SERVICES --entry storage-native.test.kscript`, with `KSCRIPT_TEST_POSTGRES` for PostgreSQL.

Verified: SQLite and PostgreSQL 17, VM and standalone, on macOS; `storage-queries`, `relations`, `many`, `email`, `fields`, `everyday`, `search`, `fake`, `targets` on SQLite.

Gaps, all in the compiler:

| Gap | Today |
| --- | --- |
| A default written as a money or duration literal | Write text: `"30s"` |
| `.field` conditions on `cidr`, `mac`, `semver`, `hex`, `port` | `where(field: value)` |
| `>` and `<` on money and durations | `==`, `in` |
| Money in a `rule` | Check it before the write |
