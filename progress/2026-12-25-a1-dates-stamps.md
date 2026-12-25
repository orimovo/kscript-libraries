# A1: time stamps, soft deletes and checked date values

25 December 2026. Rows of plans/parity in kscript-lang: 09-026, 01-110, 01-104, 09-029, 01-084, 02-047, 02-049, 15-069.

| Change | Where | Test |
| --- | --- | --- |
| `orm.Timestamps`, `orm.SoftDeletes`, `touch`, `withDeleted`, `onlyDeleted`, `restore`, `forceDelete` | kscript/orm | `tests/storage.py --entry storage-stamps.test.kscript` |
| `softDeletes()` | kscript/migration | same columns as `orm.SoftDeletes` |
| `calendar.Cron`, `calendar.DatePattern` | kscript/calendar | `examples/calendar/check.py` |
| `shortDate`, `mediumDate`, `fullDate`, `shortTime`; ⚠️ `longDate` puts the month first in en-US | kscript/i18n | `tests/i18n.py` |
| `timezone.Zone`, for a setting | kscript/timezone | `tests/timezone.py` |

## Checked here

On macOS arm64 with KScript 0.17.0: the storage tests on SQLite and PostgreSQL 17, `orm_queries`, `form_asks`, `migration`, `database_command`, `written_sql`, `orm_sql`, `i18n`, `timezone`, `localized`, the calendar example and `readme_examples`. Linux and Windows run in CI.

## Gaps

| Gap | Why |
| --- | --- |
| A field that `with [..]` brings in gives the library no type name, so `orm` reads its field name | The compiler passes a rule number. Fix in kscript-lang |
| `timezone.here()` of the proposal does not exist | A library cannot read a setting. The application declares one of the type `timezone.Zone` |
| A soft delete of a row does not reach rows that point to it | As meant. `forceDelete` runs `cascade` and `setNull` |
