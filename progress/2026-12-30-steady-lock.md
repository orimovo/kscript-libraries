# A free lock is not reported as held while the database is busy

In a file store, `shared.lock` without `wait` gave SQLite's write lock 50 ms. Where other writes kept the database busy longer, the service answered busy and `shared.lock` returned `null`, the answer for a lock that somebody holds. The relay example then answered 500 for a random key (job 163361171988, the request took 51 ms).

A call now reads first: a live lease answers busy at once, without waiting for a writer. A free lock waits for the database as every write does, up to a second, and a database that stays busy is an error that `shared.lock` throws. PostgreSQL and Redis did not have the fault.

```sh
cargo test --locked shared::     # in services/
```

Run on Linux: the command. The new test fails without the change. A test that expected `null` for a free lock in a blocked database now expects the error. PostgreSQL and Redis cases were skipped here, without their servers.

Not shown: that a slow write on the CI disk is what held the database in that job. A full lock table still answers busy, as documented.
