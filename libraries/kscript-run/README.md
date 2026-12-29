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
let dev = site->provide(environment.postgres, database: "shop")
let launch = dev->steps(before: [["prepare", "two words"]], after: ["cleanup"])
let destination = docker.deploy("staging", docker.target(staging, image))
let ready = staging->deploy(to: destination)
```

A new setup selects the host and the application's entry script. Sites default to port 8080. Changing the process kind resets its port, restart policy and health check. A KScript release after 0.18.0 starts a service or a script of a local run again where `restart:` is written. The `"on-failure"` that `as: service` has by itself counts for a deployment only. Check intervals and timeouts use seconds. Use `env(set: ..., require: ..., file: ...)` for string values, required names and a project-local file name. Pass nonempty variable names to `missing` as the available set. Keep secret values out of declarations. Explicit `config` maps merge recursively over provider defaults.

`provide` supplies required variable names and lines of [kscript-services.json](../../services/README.md) for MySql, MariaDb, Postgres, Redis, Valkey, Mailpit, Meilisearch and RustFS. Settings use loopback for `host`, where you write the password over `PASSWORD`, and service names for `docker`, with the password file under `/run/secrets` and `privateNetwork`. For `docker`, Meilisearch and RustFS are asked by name over plain HTTP, which `privateNetwork` allows. Provider constants are lower camelCase, such as `environment.mySql` and `environment.rustFs`. The last provider for a connection wins. Each service starts with a checked image, and `external: true` says that it runs elsewhere.

## Environment files

In `environments.kscript`, each named environment applies its steps to a setup. With a compiler that lowers named builder steps, list the calls inside the block, such as `environment local(default) { run(as: site, port: 8080) provide(mailpit) }`. Otherwise chain them in `fn build(setup: Setup) => setup->run(...)->provide(...)`. A child named with `extends:` starts from its parent's setup.

`provide` and `without` take one provider or a list. `provide(mailpit, image: pin)` is the same as `provide([mailpit], images: {mailpit: pin})`, for an image of your own. `check` takes whole-second durations such as `every: 30s` or `every: 1m30s`, or a number of seconds. `1500ms` is rejected.

## Local services and steps

```text
environment local {
    run(as: site, entry: "web.kscript", port: 8080)
    provide([postgres, mailpit], database: "shop")
}
```

```sh
export DATABASE_PASSWORD="$(openssl rand -hex 32)"
kscript run --env local --docker "$(realpath "$(command -v docker)")" --pass-env DATABASE_PASSWORD
```

This fetches each image that is missing, starts it, waits until it answers and then starts the application. The images are [pinned by digest](src/images.kscript), with the version and the date they were read. `kscript run --env local --plan` shows each `docker pull` first.

| Write | For |
| --- | --- |
| `provide(postgres)` | The checked image |
| `provide(postgres, image: pin)` | An image of your own, with a digest |
| `provide(postgres, external: true)` | A service that runs elsewhere already |
| `provide(postgres, database: "shop")` | The name of the database. Without it the name of the environment |
| `without(postgres)` | Leaving out one that the parent has |

| Provider | Loopback ports | Secrets that you give |
| --- | --- | --- |
| Postgres | 5432 | `DATABASE_PASSWORD`, for the user `app` |
| MySql, MariaDb | 3306 | `DATABASE_PASSWORD`, `DATABASE_ROOT_PASSWORD` |
| Redis | 6379 | `REDIS_PASSWORD` |
| Valkey | 6379 | `VALKEY_PASSWORD` |
| Mailpit | 1025, 8025 | none |
| Meilisearch | 7700 | `MEILI_MASTER_KEY` |
| RustFS | 9000, 9001 | `RUSTFS_ACCESS_KEY`, `RUSTFS_SECRET_KEY` |

- A secret is a file in the container, `/run/secrets/NAME`. It is in no command, no variable and no `docker inspect`. The root password goes only to the database.
- Each container runs without root and with a read-only disk. Its data stays in a volume, and a password does not change with a new value of the variable. ⚠️ Another version line of a database needs its data moved first.

A service of your own:

```text
service(
    name: "search", image: pin, user: "1000:1000", ports: ["9200:9200"], data: "/data", temp: ["/var/run"],
    variables: {MODE: "single"}, secretFiles: {SEARCH_KEY_FILE: "SEARCH_KEY"},
    command: ["server"], ready: ["probe"], memory: "512m"
)
```

A service that is set up by files gets them from the project:

```text
service(
    name: "web", image: pin, files: {"/etc/nginx/nginx.conf": "nginx.conf"},
    entrypoint: ["nginx", "-g"], command: ["daemon off;"]
)
```

The container gets a read-only copy of each file. A file is text of at most 64 KiB inside the project, at most 16 for a service and 256 KiB together. A link and a hidden name, such as `.env` or `.secrets`, are refused. `entrypoint` starts another program than the image does. Both work only with `kscript run` on this machine: a deployment stops with an error. They need a KScript release after 0.18.0, which refuses such a service.

`secretFiles` puts the path of the file in a variable. A name in `variables` that ends in `PASSWORD`, `SECRET`, `TOKEN` or `KEY` is refused, because the plan shows its value. `data` is kept between starts, `temp` is memory.

To renew the images run `python3 -B tools/images.py --renew`. It asks the registry for a digest, never downloads an image and never leaves the line of versions.

Use `steps` to append ordered commands before launch and after shutdown. Use argument lists to preserve spaces. No shell expands commands. Review `kscript run --plan` before granting each trusted executable with `--step-exec ABSOLUTE_PATH`, Docker with `--docker ABSOLUTE_PATH` and each required host variable with `--pass-env KEY`. A deployment to [Docker](../../providers/kscript-docker/README.md) or to [a server of your own](../../providers/kscript-server/README.md#a-database-beside-the-application) starts the same services, and [Kubernetes](../../providers/kscript-kubernetes/README.md#services-of-provide) starts those of `provide(..)`. Other targets stop with an error, and need `external: true`.

`steps(deploy: [["check-release", "production"]])` names programs that `kscript deploy` runs before anything is deployed, such as a test or a check of your own. They run in the folder of the project with no variables of yours, one after the other, and each needs `--step-exec` with its full path, beside `--exec`. One that fails stops the deployment. `kscript deploy --plan` lists them. This needs a KScript release after 0.18.0: an older one refuses to execute such a plan. There is no hook for while a site runs.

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
