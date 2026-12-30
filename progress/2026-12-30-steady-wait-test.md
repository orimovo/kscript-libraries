# The sign-in wait test no longer depends on a second measurement

`the_wait_is_longer_than_the_slowest_hash_held_takes_here` timed one hash and
asked every refused sign-in to take 90% of that. A slow first measurement on a
busy machine failed it (main run 52786855800, Intel Mac).

The provider was right: an address without an account gets the same checks as a
known one. Tests only changed. The test now asserts, for the unknown address
first and then two accounts:

- the three checks run, the slowest hash held among them;
- the wait is longer than all the checks the provider measured, added up;
- the refusal took at least that wait, which a sleep guarantees on any machine.

Checked: `accounts_tests` (66 pass, Linux). The test fails with the wait
removed, with the held kinds left out of the wait, and with no held hash checked
for an unknown address. 20 runs beside one busy loop per core: all pass.

Not checked: macOS, until the full run.
