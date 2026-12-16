# PostgreSQL deployment plans

Install [kscript/service-plan](../kscript-service-plan/README.md) and `kscript/postgres` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available PostgreSQL image before applying the plan.

```kscript
import "kscript/postgres" as environment

let target = environment { name: "staging", image: "registry.example.org/team/postgres@sha256:" + "a"->repeat(64), database: "shop" }
assert(environment.deploy("staging", target).required == ["POSTGRES_PASSWORD"])
assert(environment.settings(target).database.connections.main.database == "shop")
```

Set `port` to change the published port (default 5432). The `postgres` connection uses `user` (default `app`) and a `passwordEnv` reference (default `POSTGRES_PASSWORD`). The default database uses the environment name with hyphens replaced by underscores. Use lowercase ASCII letters, digits and underscores for database and user names, up to 63 and 32 characters respectively. The application user cannot be `root`.

The image must provide `pg_isready`. Data persists at `/var/lib/postgresql/data` in a named volume. Use a PostgreSQL 17-compatible image and volume layout. Initialization settings apply to an empty volume. Review existing users and rotate credentials separately for an existing installation.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the assertions. See the [shared contract](../kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
