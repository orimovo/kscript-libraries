# The sign-in turn test counts the turns held

**Change.** `the_second_of_two_first_sign_ins_at_once_asks_again` asks the second sign-in in a thread of its own and, until it has its answer, checks that no more than one turn is held. No product change.

**Why.** The test passed as soon as one attempt answered `busy`, so it missed a limit that holds only sometimes.

**Check.** `cargo test --release --test accounts_service the_second_of_two`.

**Measured.** linux-x64, release, 200 runs each. The real limit: no failure, idle and with two busy loops a core. A limit dropped on about half of the asks: 103 failures with the count, none without it.
