# Named environments

`kscript/run` builds a setup without opening files, reading credentials or starting processes. Use an empty parent for the first setup. A child inherits a snapshot, so editing it leaves its parent intact.

```kscript
import "kscript/run" as environment
import "kscript/docker" as docker

let base = environment.block("local", {})
let site = base->run(as: site, entry: "web.kscript")
let local = site->provide([environment.mySql, environment.mailpit])->check("/up")
let staging = environment.block("staging", local)->without([environment.mailpit])->run(in: environment.docker, port: 9090)
let image = "registry.example.org/team/shop@sha256:" + "a"->repeat(64)
let pin = "registry.example.org/team/mailpit@sha256:" + "b"->repeat(64)
let dev = site->provide([environment.mailpit], images: {mailpit: pin})
let launch = dev->steps(before: [["prepare", "two words"]], after: ["cleanup"])
let destination = docker.deploy("staging", docker.target(staging, image))
let ready = staging->deploy(to: destination)
```

A new setup selects the host and the application's entry script. Sites default to port 8080. Changing the process kind resets its port, restart policy and health check. Check intervals and timeouts use seconds. Use `env(set: ..., require: ..., file: ...)` for string values, required names and a project-local file name. Pass nonempty variable names to `missing` as the available set. Keep secret values out of declarations. Explicit `config` maps merge recursively over provider defaults.

`provide` supplies connection settings and required variable names for MySql, MariaDb, Postgres, Redis, Valkey, Mailpit, Meilisearch and RustFS. Settings use loopback for `host` and service names for `docker`. Provider constants are lower camelCase, such as `environment.mySql` and `environment.rustFs`. The last provider for a connection wins. Without an image, the application connects to an existing service.

## Environment files

In `environments.kscript`, each named environment applies its steps to a setup. With a compiler that lowers named builder steps, list the calls inside the block, such as `environment local(default) { run(as: site, port: 8080) provide(mailpit, image: pin) }`. Otherwise chain them in `fn build(setup: Setup) => setup->run(...)->provide(...)`. A child named with `extends:` starts from its parent's setup.

`provide` and `without` take one provider or a list. `provide(mailpit, image: pin)` is the same as `provide([mailpit], images: {mailpit: pin})`. `check` takes whole-second durations such as `every: 30s` or `every: 1m30s`, or a number of seconds. `1500ms` is rejected.

## Local services and steps

Pass digest-pinned images keyed by provider name to `provide` for managed sidecars. A child inherits those pins and recomputes its database name. Repeating `provide` for a provider without its pin returns it to external management. Use `without` to remove the provider, its generated service and its requirements. Published ports bind to loopback. A host port can only be assigned once.

Choose reviewed images with a default command that configures the service from its environment and includes the indicated readiness executable. The example digests are placeholders.

| Provider | Loopback ports | Required environment names | Readiness |
| --- | --- | --- | --- |
| MySql | 3306 | MYSQL_PASSWORD, MYSQL_ROOT_PASSWORD | mysqladmin ping |
| MariaDb | 3306 | MARIADB_PASSWORD, MARIADB_ROOT_PASSWORD | healthcheck.sh |
| Postgres | 5432 | POSTGRES_PASSWORD | pg_isready |
| Redis | 6379 | REDIS_PASSWORD | redis-ready |
| Valkey | 6379 | VALKEY_PASSWORD | valkey-ready |
| Mailpit | 1025, 8025 | none | /mailpit readyz |
| Meilisearch | 7700 | MEILI_MASTER_KEY | curl /health |
| RustFS | 9000, 9001 | RUSTFS_ACCESS_KEY, RUSTFS_SECRET_KEY | curl /health |

Redis and Valkey require images that enforce authentication using the named password and provide a readiness executable that checks an authenticated ping. Stock images may ignore those variables. Verify both requirements before granting Docker access. Database root passwords belong only to the sidecar. The application's `missing` check covers its own required names.

For a custom sidecar, use `service(name: "db", image: pin, ports: ["15432:5432"], command: ["server"], ready: ["probe"], data: "/data", memory: "128m", readOnly: true, variables: {MODE: "dev"}, required: ["DB_PASSWORD"])`. The data path is a persistent named volume's absolute mount point inside the container. Supply nonsecret literal values via `variables` and credential names via `required`. Keep credentials out of commands and readiness probes.

Use `steps` to append ordered commands before launch and after shutdown. Use argument lists to preserve spaces. No shell expands commands. Review `kscript run --plan` before granting each trusted executable with `--step-exec ABSOLUTE_PATH`, Docker with `--docker ABSOLUTE_PATH` and each required host variable with `--pass-env KEY`. The local launch plan does not change deployment. The Docker deployment provider accepts image-only custom sidecars.

Use `run(as: site, reload: true)` for a single-worker development site. Valid application edits take effect on the next request without restarting services. Invalid changes leave the previous program running. Explicit script runs skip the lifecycle. A managed launch starts services, checks readiness and runs startup steps. On application exit or graceful site shutdown, the host runs shutdown steps and stops containers in reverse order. Persistent data volumes remain. See the [managed site example](https://github.com/orimovo/kscript-lang/tree/main/examples/run/managed).

## Values of a deployed app

```text
environment production {
    run(as: site, entry: "web.kscript", port: 8080)
    config({greeting: "Hello"})
    env(set: {REGION_NAME: "Europe"}, require: ["DATABASE_URL"])
    deploy(to: fly(app: "shop", image: pin, secrets: ["DATABASE_URL"]))
}
```

| Write | How it reaches the app |
| --- | --- |
| `config({..})` | Built into the program, if the app has [settings](../kscript-settings/README.md) |
| `env(set: {..})` | The target sends it as a variable. A target that does not send it stops the plan and names it |
| `env(require: [..])` | You give it to the target. It is only needed for a name that is not a setting |

Never write a secret here: the plan shows these values.

An app with `kscript/settings` also gets a list of names in `kscript deploy --env production --plan`:

| Key | Settings with |
| --- | --- |
| `settings.carried` | A value that goes along, in the program or through the target |
| `settings.server` | No value yet. The target must have a place for each one, or the plan stops |
| `settings.optional` | No value and no need for one |

The program holds these values only when it is built with the name: `kscript build web.kscript --env production --out shop`. It reads a variable only when its command allows it: `shop --serve --listen 127.0.0.1:8080 --read-env DATABASE_URL`.

## Deployment

Use a reviewed provider's `deploy` result as the destination. The handler checks the plan shape and program conventions. It cannot authenticate hand-written plans or check all arguments and input. Review the selected provider and project before granting execution. A child must bind its own destination because a rendered plan may contain its parent's deployment paths. Only the destination's four fields reach the deployment host. A provider that builds or uploads first gives a list of steps instead: Docker with settings of its own, `rsync` over SSH, or the server receiver. The example uses a placeholder image and assumes the database is reachable on the Docker network.

Run `python3 -B libraries/kscript-run/tests/plans.py /path/to/kscript` from the library checkout for offline VM, standalone and provider comparisons.
