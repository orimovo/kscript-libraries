# Docker Compose plans

[kscript/docker](src/index.kscript) turns a setup and a pinned worker image into Compose JSON. It has no dependencies or host grants. It reads no variables of your machine, writes no files and never runs Docker.

## Render a site

Install this package and [kscript/providers](../../libraries/kscript-providers/README.md) in a development or CI planner. The sample digests are placeholders.

```kscript
import "kscript/docker" as docker
import "kscript/providers" as providers

let image = "registry.example.org/acme/worker@sha256:" + "1"->repeat(64)
let cache = "registry.example.org/acme/cache@sha256:" + "a"->repeat(64)
let plan = providers(name: "production", kind: providers.Process.site) {
    run(entry: "web.kscript", port: 8080)
    service(name: "cache", image: cache)
    env(require: ["TOKEN"])
    check(path: "/health")
}
echo docker.compose(plan, image)
```

Keep setup names unique across deployments, as Compose uses the name to identify the project. Review the environment, Compose overrides and target Docker context before using any arguments.

## Prepare a command

To register a site, import the package as `environment` in `environments/staging.kscript`. Use a top-level block with a literal name. Omit `let site =` and the final plan assignment in the project file. Replace this sample digest with the digest of your prebuilt image.

```kscript
import "kscript/docker" as environment

let site = environment {
    name: "staging",
    image: "registry.example.org/team/site@sha256:" + "a"->repeat(64),
    port: 8080,
    health: "/health"
}
let plan = environment.deploy("staging", site)
```

Run `kscript deploy --list` and `kscript deploy --env staging --plan` to inspect the registration and the Compose document. Run `kscript deploy --lock` after reviewing the command inputs. For services, dependencies or inherited settings, [supply `setup:`](../../examples/deploy/environments.kscript) with the same name instead of the site options `port`, `restart`, `require` and `health`.

### Networks, volumes and memory

`networks: ["edge"]` and `volumes: {shop_data: "/data"}` join networks and mount volumes that already exist on that Docker host. `memory: "512m"` limits the container and `container: "shop-web"` names it. All four also work in `docker(...)` of a run environment. To mount a folder or deploy to a server, use [kscript/server](../kscript-server/README.md#build-and-run-a-whole-site).

### Build on this machine

`docker(build: ...)` takes a Dockerfile in place of `image`. [kscript/server](../kscript-server/README.md#save-data) writes one, so the image is the one that your server gets.

```kscript
import "kscript/run" as environment
import "kscript/docker" as docker
import "kscript/server" as server

environment shop {
    run(as: site, entry: "main.kscript", port: 8000)
    check("/api/health")
    deploy(to: docker(volumes: {shop_data: "/data"}, build: server.recipe(server.Build(
        repository: "docker.io/local/shop", entry: "main.kscript",
        base: "docker.io/library/debian@sha256:" + "a"->repeat(64),
        compiler: {version: "0.17.0", sha256: "c"->repeat(64)}
    ), port: 8000, folders: ["/data"])))
}
```

Set `DEPLOY_ROOT` to the full path of the project and give `--pass-env DEPLOY_ROOT`. Compose builds from that folder, so list `**/.env*` in `.dockerignore`. The first run makes the volumes, and `docker compose down` keeps them. `kscript make docker` writes such a file for a project. The first build can take longer than the 300 seconds of one deployment. Run it again then: Docker keeps the finished steps.

### Develop in a container

`develop: true` runs the project in Docker as it is on your machine. Nothing is compiled: the image holds the compiler, and the project is mounted read-only. The services of `provide(..)` run beside it.

```kscript
import "kscript/run" as environment
import "kscript/docker" as docker
import "kscript/server" as server

environment dev {
    run(as: site, entry: "main.kscript", port: 8000)
    deploy(to: docker(develop: true, build: server.recipe(server.Build(
        repository: "docker.io/local/dev", entry: "main.kscript",
        base: "docker.io/library/debian@sha256:" + "a"->repeat(64),
        compiler: {version: "0.18.0", sha256: "c"->repeat(64)}
    ), port: 8000, develop: true)))
}
```

Run `kscript deploy dev --exec "$(realpath "$(command -v docker)")" --pass-env DEPLOY_ROOT`, and run it again after you save: ⚠️ nothing reloads in a container, so each run starts the application again. The program runs with `--locked`, and with `--env none` unless the build names an `environment`.

The project needs a `.secrets` folder, which may be empty. Without one, Docker does not start the container.

⚠️ The container reads the whole project folder, `.env` files and `.git` too. Only the `.secrets` folder at its top is covered, not one in a subfolder. Use it on your own machine, not on a server.

### Deploy from a run environment

With a compiler that lowers deployment destinations ([F13](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f13--deploy-inside-the-environment-block)), declare the target inside a [`kscript/run`](../../libraries/kscript-run/README.md) environment: `environment staging { run(as: site, entry: "web.kscript", port: 8080) deploy(to: docker(image: pin)) }`. `docker(...)` lowers to `docker.destination(setup: ..., image: ...)`, which renders the setup built so far. The plan matches a registration with the same settings. A child environment must repeat `deploy`.

| In the environment block | What reaches the app |
| --- | --- |
| `env(set: {REGION_NAME: "Europe"})` | The value, in the Compose document. The plan shows it, so never put a secret here |
| `env(require: ["DATABASE_URL"])` | The name. Compose takes the value from the caller, who allows it with `--pass-env DATABASE_URL` |

Use `docker.target(plan, image)` to construct a `docker.Environment`. Calling `docker.deploy("production", target)` with that value checks the setup name and returns four fields for a trusted caller. The `program` is `docker`, `args` selects the project and requests `up --detach --no-build --wait`, `input` supplies the Compose document on standard input and `required` lists the environment variable names. Use this action for long-running workloads. A one-shot process may exit before Compose finishes waiting.

For file-based use, save the string from `docker.compose` as `compose.json` in a dedicated, trusted project directory.

`docker.argv(action)` returns separate arguments beginning with `["docker", "compose", "-f", "compose.json"]`. The allowed actions are `config` (adds `--quiet`), `up` (adds `--detach --no-build`), `ps`, `logs`, `stop` and `down`. A separate trusted caller chooses whether to execute each action. Preserve argument boundaries. Never send printed lists to a shell.

## Image and setup contract

- Supply a reviewed image with the compiled worker as its entry point. The planner validates the relative `.kscript` path but does not build, inspect, fetch or verify an image. All images must already be present by digest. Use a dotted registry and repository, then `@sha256:` and 64 lowercase hex digits. The registry and repository together allow 255 characters. Tags, ports and credentials are excluded.
- The worker runs as UID/GID 65532 with a read-only root, no additional Linux privileges, all capabilities dropped and `KSCRIPT_ENV=prod`. Select `no`, `on-failure`, `always` or `unless-stopped` for restart. A site publishes only `127.0.0.1:port:port` on the host. Its entry point must listen on a reachable interface **inside** the container, for example the [KScript HTTP worker](../../libraries/kscript-http/README.md) with `--serve --listen-public` and the exact container IPv4 address and port. Loopback-only binding is unreachable through a published port. Wildcard listeners are rejected. Scripts and background services use port zero and publish nothing.
- Optional site health checks require `curl` in the worker image. Compose runs an HTTP GET on loopback inside the container using the exec form. Use it only when the image also serves the probe on loopback. A single KScript listener bound to the container interface needs a separate probe endpoint or an external check. Supply `/` or slash-separated name segments, up to 240 characters. Interval and timeout each accept 1–3600 seconds and retries accept 1–100. An unhealthy status alone does not trigger a process restart.
- Up to 32 services of `provide(..)` and `service(..)` run beside the worker, with their user, data, command and check. The worker starts when each one answers. The address of a service is its name, such as `postgres:5432`, and no port of `provide(..)` is opened.
- A secret of a service is the file `.secrets/NAME` in the folder of `DEPLOY_ROOT`, with mode 0444 in a folder with mode 0700. `openssl rand -hex 32` makes a value. A name that the worker requires too reaches it as `NAME_FILE`, the path of that file. Keep `.secrets` out of Git and in `.dockerignore`.
- Required worker environment names become Compose expressions such as `${TOKEN:?required}`. Compose resolves them from the caller's environment or env file. Values of `env(set:)` or `variables:` are written as they are, and a dollar sign in one is never read as a variable. Use up to 64 unique names matching `[A-Z_][A-Z0-9_]{0,127}`. The planner reserves `KSCRIPT_ENV` and rejects [process controls](src/index.kscript) such as `PATH`, `HOME`, proxy and certificate settings, and names starting with `LD_`, `DYLD_`, `DOCKER_`, `COMPOSE_`, `XDG_`, `GODEBUG` or `CURL_`. Review the names before supplying any values. Resolved values can appear in container metadata. Application settings and other extra setup fields stay out of the document.
- For independent use, supply a [`docker.Setup`](src/index.kscript) directly. Use empty maps for absent services and health, and an empty list for absent required names. Project names, service names, entry path segments, registry labels, repository segments and health path segments accept 1–63 lowercase ASCII letters, digits and interior hyphens. The name `worker` is reserved for the application service. Entry paths allow up to 240 characters including the extension.

Run `python3 -B tests/docker.py /path/to/kscript` from the repository root to check locked VM and standalone rendering without Docker. The standalone build needs a Rust compiler and native linker.
