# MySQL and MariaDB follow-ups

Release note: if you use `->atomic()` on MySQL or MariaDB with `kscript-services` 0.1.0-rc.48 or older, update to 0.1.0-rc.49.

The READMEs of `kscript/sql`, `kscript/orm` and `kscript/migration` now say that a read and then a write outside `->atomic()` can overwrite another change, and what `ignoreCase()` takes as equal.

The typed models and migrations run on MariaDB 11.8 and MySQL 8.4 in `branch.yml`, and in a job of `libraries.yml` that merges and releases wait for. Before, no run for main started those servers.
