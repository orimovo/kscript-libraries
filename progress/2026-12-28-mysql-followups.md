# MySQL and MariaDB follow-ups

Release note: if you use `->atomic()` on MySQL or MariaDB with `kscript-services` 0.1.0-rc.48 or older, update to 0.1.0-rc.49.

The READMEs of `kscript/sql`, `kscript/orm` and `kscript/migration` now say that a read and then a write outside `->atomic()` can overwrite another change, and what `ignoreCase()` takes as equal.

The CI part that runs the typed models and migrations on MariaDB 11.8 now runs them on MySQL 8.4 too.
