# The race for one lock asks again after busy

2027-01-01. `one_of_many_gets_a_lock_or_adds_a_value` failed once on a CI runner with `busy`.

The service is right: `lock` waits by polling, is not first come, first served (services README),
and answers busy only when the whole wait has passed with somebody holding the lock every time it
looked. The test wanted each of eight threads to get each of five turns within 2 seconds, which is
not promised. It now asks again after `busy`, as `kscript/shared` does for a long wait, and also
checks that `busy` does not come before the wait is over. One holder at a time and the count of
turns are checked as before.

Run on Linux: `cargo test --locked shared::tests::one_of_many` ten times, and once with a wait of
1 ms so that callers are passed over. PostgreSQL and Redis cases were skipped here.
