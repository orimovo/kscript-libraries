# Split the typed database checks

On [main after #503](https://github.com/orimovo/kscript-libraries/actions/runs/52558647281)
the typed server scripts took 128 seconds after their inputs arrived.
MySQL took about 35 seconds for the query script alone. Run the first
18 scripts on one Linux worker and the last 11 including queries on a
second. Both workers test MariaDB and MySQL. Each database is still
reset before every script. Both workers gate CI and publication.

Run `python3 -B tests/cut_release.py -k server`. The new check caught
duplicate execution of all 29 cases on both ports before the split.
It now proves both workers together run exactly the full branch list
in order, with a reset per command and an error on an unknown partition.
All 46 release workflow tests passed. Measure the hosted runtime and
extra Linux runner time with both real servers after merge.
