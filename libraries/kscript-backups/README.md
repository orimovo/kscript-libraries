# Database backup deployment plans

Generate a Compose plan for a PostgreSQL, MySQL or MariaDB backup. The example makes a single PostgreSQL backup when applied. The example uses a placeholder digest and runs without host permissions.

```kscript
import "kscript/backups" as environment

let target = environment {
    name: "staging", image: "registry.example.org/team/postgres@sha256:" + "a"->repeat(64),
    database: "shop", scheduled: false
}
assert(environment.deploy("staging", target).program == "docker")
```

Install `kscript/backups` and use a reviewed, locally available image by digest. Copy the import and the bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the assertion. Use `kscript deploy --list`, `kscript deploy --lock` and `kscript deploy --env staging --plan` to review the command and JSON for Docker Compose. The package never invokes Docker itself.

## Source and credentials

- Select `kind` from `environment.Database.postgres` (default), `environment.Database.mysql` or `environment.Database.mariadb`. Use the matching database image and client version. The image needs `pg_dump`, `mysqldump` or `mariadb-dump`, a POSIX shell, gzip and standard Unix tools including `mktemp`.
- `service` defaults to the engine name. Use the server's default database port. Set `network` to an existing Docker network such as `shop_default` when targeting a separate project. Choose a database and a least-privilege `user` with dump permissions. Its default is `app`.
- `passwordEnv` names a variable ending in `_PASSWORD`. It defaults to `POSTGRES_PASSWORD`, `MYSQL_PASSWORD` or `MARIADB_PASSWORD`. Supply a nonempty value through the caller's environment and grant each name with `--pass-env NAME`. Never put a credential in an environment block. The plan contains only references. Resolved credentials can appear in container metadata.

## Timing and retention

By default, `beforeDeploy` and `scheduled` are true. Each application of the plan recreates the worker, runs a backup immediately and waits for readiness. The worker repeats every `every` seconds (default 86400, minimum 60). With `beforeDeploy: false`, the worker waits one interval before its first backup. Failures clear readiness and retry at the next interval. Monitor container health and logs.

Set `scheduled: false` for a single backup. Run this target as a separate prerequisite in the release pipeline and stop on failure. The package cannot intercept other providers' deployments. A missing database fails the dump. Allow enough time within the command host's execution timeout.

The project volume `<name>_dumps` holds files under `/backups/<folder>` with `folder` defaulting to `backups`. Reserve the folder for this writer. A failed or empty dump never replaces a previous file. The worker tests the gzip archive before publishing it and keeps the newest `keep` completed backups for this database (default 7, range 1–1000). Protect the volume and test restores separately. PostgreSQL dumps include drop statements.

For an S3 copy, include `rclone` in the same reviewed image. Set `bucket`, optional `prefix` and `region`, and distinct `accessKeyEnv` and `secretKeyEnv` names ending in `_KEY`. Grant both names. Use `endpoint` only for a trusted S3-compatible HTTPS origin. The worker copies completed backups after each dump. A copy failure leaves the local archive intact and reports failure. Configure remote retention through bucket lifecycle rules. No remote objects are deleted.

Use a dedicated project name and a trusted Compose installation. The planner validates the lowercase registry, repository and SHA-256 digest. It never pulls or verifies the image. Names use lowercase ASCII letters, digits and interior hyphens, up to 63 characters. External volume and network names may also use underscores and dots. Check access to each named resource before granting execution.

Run `python3 -B libraries/kscript-backups/tests/plans.py /path/to/kscript` from the repository root to check all four add-ons offline. Add `--compose /path/to/docker-compose` for local configuration validation.
