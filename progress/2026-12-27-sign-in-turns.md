# Sign-ins take turns while imported hashes are held

27 December 2026. `kscript-services` 0.1.0-rc.39, `kscript/auth` 0.1.0-rc.24. The rule and the measured figures are under [sign-ins while imported hashes are held](../services/README.md#sign-ins-while-imported-hashes-are-held).

| Decision | Reason |
| --- | --- |
| Password checks at once are limited | So that sign-ins leave a worker free for other requests |
| The limit is the lower of one fewer than the workers that serve and the processor cores, and at least 1. The user's decision of 27 December | A worker runs one check at a time, so a limit of the worker count or more refuses nothing. Any fixed number above 1 does that on a server with two workers |
| Unknown worker count means 1 | A larger guess could be the worker count or more |
| No more checks run at once than there are cores | Checks that share a core can take longer than a request has. Cores as the provider may use them: on Linux with affinity and a CPU quota |
| Every refused sign-in takes the same work while imported hashes are held | So that a refusal is alike for every address |
| The host tells the count in `KSCRIPT_SERVE_WORKERS` | The provider cannot know it. A KScript without it stays at 1, so the compiler range does not change |

| ⚠️ Good to know | |
| --- | --- |
| 1 worker | Not helped by any limit |
| Follow-up after the merge | Sign-in speed with several imported kinds |
| 1 and 2 workers | The limit is 1 |
| Not tested here | That a host sets the variable on each provider it starts while serving, and removes an inherited one. That test belongs in kscript-lang |

Checks: `cargo test --locked --manifest-path services/Cargo.toml accounts_tests`.

The merge queue dropped this twice on Windows: a case of `tests/io_files.py` passed its 30 s limit. It replaced a log on every line until the loop noticed, which a loop does after each 64 KiB, so about 1,300 replacements that each reach the disk. It now replaces the log once and expects the same `KS_FILE_CHANGED`.
