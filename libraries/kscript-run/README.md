# Named environments

`kscript/run` builds a setup without opening files, reading credentials or starting processes. Use an empty parent for the first setup. A child inherits a snapshot, so editing it leaves its parent intact.

```kscript
import "kscript/run" as environment
import "kscript/docker" as docker

let base = environment.block("local", {})
let site = base->run(as: site, entry: "web.kscript")
let local = site->provide([environment.MySql, environment.Mailpit])->check("/up")
let staging = environment.block("staging", local)->without([environment.Mailpit])->run(in: environment.Docker, port: 9090)
assert(staging->missing([]) == ["MYSQL_PASSWORD"])
assert(local.settings.database.connections.main.host == "127.0.0.1")
assert(staging.settings.database.connections.main.host == "mysql")
let image = "registry.example.org/team/shop@sha256:" + "a"->repeat(64)
let destination = docker.deploy("staging", docker.target(staging, image))
let ready = staging->deploy(to: destination)
assert(environment.plan("staging", ready).required == ["MYSQL_PASSWORD"])
```

A new setup selects the host and the application's entry script. Sites default to port 8080. Changing the process kind resets its port, restart policy and health check. Check intervals and timeouts use seconds. Use `env(set: ..., require: ..., file: ...)` for string values, required names and a project-local file name. Pass nonempty variable names to `missing` as the available set. Keep secret values out of declarations. Explicit `config` maps merge recursively over provider defaults.

`provide` supplies connection settings and required variable names for MySql, MariaDb, Postgres, Redis, Valkey, Mailpit, Meilisearch and RustFS. Settings use loopback for Host and service names for Docker. The last provider for a connection wins. Use `without` to remove providers and their requirements. Use `service(name: ..., image: ...)` to supply a pinned sidecar image. Connection defaults assume an existing service. Provision it separately with its provider for volumes, credentials and readiness checks. Steps are ordered string lists for inspection only.

Use a reviewed provider's `deploy` result as the destination. The handler checks the plan shape and program conventions. It cannot authenticate hand-written plans or check all arguments and input. Review the selected provider and project before granting execution. A child must bind its own destination because a rendered plan may contain its parent's deployment paths. Only the destination's four fields reach the deployment host. The example uses a placeholder image and assumes the database is reachable on the Docker network.

Run `python3 -B libraries/kscript-run/tests/plans.py /path/to/kscript` from the library checkout for offline VM, standalone and provider comparisons.
