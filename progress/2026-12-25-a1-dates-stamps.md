# A1: time stamps, soft deletes and checked date values

25 December 2026. Rows of plans/parity in kscript-lang: 09-026, 01-110, 01-104, 09-029, 01-084, 02-047, 02-049, 15-069.

| Change | Where | Test |
| --- | --- | --- |
| `orm.Timestamps`, `orm.SoftDeletes`, `touch`, `withDeleted`, `onlyDeleted`, `restore`, `forceDelete` | kscript/orm | `tests/storage.py --entry storage-stamps.test.kscript` |
| `softDeletes()` | kscript/migration | same columns as `orm.SoftDeletes` |
| `calendar.Cron`, `calendar.DatePattern` | kscript/calendar | `examples/calendar/check.py` |
| `shortDate`, `mediumDate`, `fullDate`, `shortTime`; ⚠️ `longDate` puts the month first in en-US | kscript/i18n | `tests/i18n.py` |
| `timezone.Zone`, for a setting | kscript/timezone | `tests/timezone.py` |

## After the review

| Finding | Now |
| --- | --- |
| `onlyDeleted()` then `delete` or `forceDelete` reached a live row | Both return false |
| `update(id, record)` wrote the old `updated_at` back | The three times are left out of `update` |
| `link` and `create` took the ID of a deleted row | `link` throws `NotFound`; `create` and `update` throw `Validation`. The test is part of the write, so it costs no query |
| `calendar.DatePattern` took `d`, `...` and `T` | Refused. A run that is too long is still found when it is used |
| A model with its own `deleted_at` and no soft delete refused every new pointer to it | ⚠️ The name is reserved: such a model is refused where it is declared |

## Checked here

On macOS arm64 with KScript 0.17.0: the storage tests on SQLite and PostgreSQL 17, `orm_queries`, `form_asks`, `migration`, `database_command`, `written_sql`, `orm_sql`, `i18n`, `timezone`, `localized`, the calendar example and `readme_examples`. Linux and Windows run in CI.

## Gaps

| Gap | Why |
| --- | --- |
| A field that `with [..]` brings in gives the library no type name, so `orm` reads its field name | The compiler passes a rule number. Fix in kscript-lang |
| `timezone.here()` of the proposal does not exist | A library cannot read a setting. The application declares one of the type `timezone.Zone` |
| A soft delete of a row does not reach rows that point to it | As meant. `forceDelete` runs `cascade` and `setNull` |
| A deleted column under another name is known only through a `BelongsTo` | A reference holds a table and a key, no more |
