# Group N2: data and queues

| Row | What | Test |
| --- | --- | --- |
| 09-131 | A fault in a migration plan names the migration and the step | `libraries/kscript-migration/src/migration.test.kscript` |
| 09-114, 15-121 | Already built: `kscript db seed [NAME]` and `fresh --seed` | `tests/database_command.py` (`seeders`, `confirmed`) |
| 09-097 | Columns named after field types (`email`, `uuid`, `date`, `datetime`, `json`, `password`, `enum`); text keys through `primary`. A `handle` field stays `text` (the name is taken by the compiler) | `libraries/kscript-migration/src/migration.test.kscript` |
| 09-090, 09-091 | `sql.tables`, `hasTable`, `columns`, `indexes`, `references` on both databases | `tests/storage-tables.test.kscript` |
| 09-109 | A migration names a seeder, `seed("2_titles")`, and one `db migrate` runs it at its place, once | `tests/database_command.py` `stepped` (SQLite and PostgreSQL), `migration.test.kscript` |
| 09-017, 10-025, 10-060, 15-063, 15-117 (services part) | `databases`, `redisNamed`, `jobsNamed` in kscript-services.json; routed frames `sql.on`, `redis.on`, `queue.on` | `tests/service_named.rs` |
| 09-071 | `Book->fake(3, values: {..})` saves rows that follow the field rules, with linked rows | `tests/storage-fake.test.kscript` (SQLite and PostgreSQL) |
| 10-060 | `queue Reports(connection: "slow")` keeps a queue, its schedules, workers and failed jobs in a store of `jobsNamed` | `tests/queue_connections.py` (SQLite) |
| 02-115 | `calendar.addSpan`, `spanBetween` with years and months | `libraries/kscript-calendar/src/calendar.test.kscript` |
| 09-093 | `sql.sent()`: the statements a test sent, without their values | `services/src/storage/tests.rs`, `tests/storage-queries.test.kscript` |
| 10-035 | A job may wait 366 days; `dispatch` takes `at:` last. ⚠️ A job field named `at` no longer builds | `tests/job-blocks.test.kscript`, `services/src/jobs/tests.rs` |
| 09-052, 09-068, 09-032 | `pick`, `claim`, `handOver` | `tests/storage-queries.test.kscript` |

## After the read of 242

| Change | Test |
| --- | --- |
| `claim` takes no more than its limit on PostgreSQL (`= ANY(ARRAY(..))`; `IN` took 40 of 40 for `claim(2)` under nested loops) | `tests/storage-claim.test.kscript` with `--nested-loops` |
| Two programs claim at once; a held row is skipped | `tests/claim_race.py` |
| A prepared job keeps the moment of `at:` (`due`), so a later send does not run late. `at:` only on the first job of a chain | `tests/job-blocks.test.kscript` |
| The `handOver` example forgets the guest id and says to call it after the sign-in check | README |

## Read findings and red checks, 26 December

| Finding | Repair | Test |
| --- | --- | --- |
| Chains from two job stores used one key, as each store numbers its own jobs: a next job was lost. New with named stores | The key names the store | `tests/queue_connections.py` |
| `dispatch(on:, at:)` read the clock of `jobs`, so it failed with only `jobsNamed` | It reads the clock of the job's store | `tests/queue_connections.py` |
| `kscript/job` needed `kscript/calendar` for `at:`: its examples got `KS_IMPORT`, and a project that declares its libraries by hand would too | The job library names the shape of the moment and counts it itself, so it needs no calendar | `tests/job-blocks.test.kscript`, `tests/library_examples.py` without a service |
