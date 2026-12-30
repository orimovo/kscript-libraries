# companion-linux no longer runs a thread for each core in every group

The Linux store tests failed in the merge queue (run 52796295409): six tests in
the Redis, MySQL, OIDC and account groups, on the same commit that passed the
full run before. Five groups ran at once beside PostgreSQL, MariaDB and Redis on
four cores, and three of them used four test threads each: up to 14 in all. Each
group now gets two, so up to 8. No limit of the provider changes, and nothing is
retried.

MySQL gave `sql_limit` where `sql_busy` is expected. The mapping is right: the
server reports a lock wait that ran out (1205) after 3 s as `sql_busy`. On the
loaded runner it had not answered after the 5 s statement limit of the provider,
which is `sql_limit`.

Not proven: that the load was the only cause. One green run cannot show that the
failure does not come back.
