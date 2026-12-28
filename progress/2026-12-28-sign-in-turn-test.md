# The test of two sign-ins at once no longer depends on timing

28 December. `the_second_of_two_first_sign_ins_at_once_asks_again` failed once on libraries main: the first sign-in had ended before the test saw its turn.

A check holds its turn for one hash, and nothing outside the service can hold it there. The test now signs two in at once, with a fresh account each time, until the second is answered `busy`, 20 times at most. A miss is allowed only as a successful sign-in, and every first one still has to succeed. No product code changed.

Checked: 200 release runs under load passed. With the limit of turns broken on purpose the test fails. The old test did not fail in 200 such runs, so the cause is read from the code and not reproduced. Not run: PostgreSQL, Redis, macOS, Windows.
