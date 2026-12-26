# A job ack on a busy store no longer fails the test

Tests only. `jobs::tests::many_workers_each_get_their_own_jobs` failed once on windows-11-arm with `storage` (`services/src/jobs/tests.rs:451`).

| Item | Detail |
| --- | --- |
| Likely cause (from the code, not reproduced) | Eight workers write at once, and the ack was asked only once. On SQLite a busy store after 3 s is `storage` |
| Change | The ack is asked with `patient`, as other calls in these tests. It must still answer `1` |
| Why it stays strict | The ack is one `DELETE`; a busy one changes nothing |

Check: `cargo test --locked --manifest-path services/Cargo.toml -- jobs::tests::many_workers`.
