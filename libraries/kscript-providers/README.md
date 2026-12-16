# Development and deployment plans

[kscript/providers](src/index.kscript) builds named environments and returns argument lists for host and Docker jobs. Planning is pure. It reads no files or environment variables, opens no sockets and launches no processes. There are no hooks, command overrides or implicit host grants.

## Try both plans offline

From the libraries repository root, copy the [example](../../examples/providers/plans.kscript) and package under one project root. Use a development shell with `KSCRIPT_ENV` unset. The example uses the [typed block syntax](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#typed-blocks-from-libraries) from the matching compiler on main and the accompanying providers package.

```sh
project=$(mktemp -d)
cp examples/providers/* "$project/"
cp -R libraries/kscript-providers "$project/"
cd "$project"
kscript check plans.kscript --env local --locked
kscript run plans.kscript --env local --locked
kscript build plans.kscript --out planner --env ci --locked
./planner
```

Both runs print the same seven lists, including missing variable names and the staging site command. The image digests are illustrative. Docker and a target project are unnecessary to inspect the plans.

The [example manifest](../../examples/providers/kscript.json) labels the dependency `dev`, `ci` and `providers`. Any one of these omissions excludes the package. CI can use `kscript lib get --omit=local` and still import it. The developer labels also prevent production imports even without an omission. Keep these labels in consuming applications. The compiler enforces the restriction from the application manifest. The package itself has no access to the caller's environment.

## Build named environments

Choose the import alias to name the block. The header calls the exported `block` function. Each child takes the previous setup and returns the next one. Use `run`, `service`, `without`, `env`, `config` or `check` inside this block. The compiler checks literal process kinds, site ports and required variable lists. The library validates paths, image digests and combinations of fields when you run the plan.

```kscript
import "kscript/providers" as environment

let database = "registry.example.org/acme/database@sha256:" + "b"->repeat(64)
let live: environment.Setup = environment(name: "production", kind: environment.Process.site) {
    run(entry: "web.kscript", restart: "unless-stopped")
    service(name: "db", image: database)
    env(require: ["DB_PASSWORD"])
    config(settings: {app: {name: "Shop", debug: false}})
    check(path: "/up")
}
let stage = environment(name: "stage", parent: live, port: 9090) {
    config(settings: {app: {name: "Preview"}})
}
assert(live.port == 8080 and stage.port == 9090)
assert(stage.settings.app.name == "Preview" and not stage.settings.app.debug)
echo stage->missing([])
echo stage->host(environment.Profile.local)
```

Only `name` is required. `kind` accepts `"script"`, `"site"` or `"service"`, including enum values such as `environment.Process.site`. Omit `port` for scripts and services. Supply a pinned image for each service. Use `check(path: "/up", every: 60)` to override the default probe interval.

Each block or method returns a snapshot. Here `stage` keeps the database, variable names, health check, restart policy and `app.debug`. The production port and title stay unchanged. Names follow the same rules as directory names below. The caller selects a snapshot explicitly. For CLI discovery, pass a setup to the [Docker command provider](../../examples/deploy/README.md) in a bare top-level block. An assigned setup by itself does not register a target.

The call `environment.block(name: "stage", parent: live, port: 9090, settings: {app: {name: "Preview"}})` builds the same staging plan. Existing builders such as `environment.setup("stage", parent: live)->run(port: 9090)` still work.

| Method | Behaviour |
| --- | --- |
| `setup(name, parent: ...)` | Start from a parent or a script named `main.kscript` with restart policy `no`. |
| `run(kind, entry, port: ..., restart: ...)` | Change any subset. Switching kind clears health and resets the port and restart policy. A site defaults to 8080 and accepts 1–65535. Scripts and services use 0. Sites and services default to `on-failure`. Other policies are `no`, `always` and `unless-stopped`. |
| `service(name, image)`, `without(names)` | Add or replace a pinned image by name, or remove a list of names. Up to 32 services. The application reserves `worker`. |
| `env(require: names)`, `missing(available)` | Keep up to 64 distinct required names in order. Pass available names to get the missing ones. Names match `[A-Z_][A-Z0-9_]{0,127}` and exclude `KSCRIPT_ENV`. Supply names only, never values. |
| `config(settings)` | Merge nested maps into `.settings`. Other values replace earlier values. Keep secrets out of settings and plans. |
| `check(path, every: 30, timeout: 5, tries: 3)` | Record a site health check. Use `/` or slash-separated directory names starting with `/` up to 240 characters. Both times are 1–3600 seconds and attempts are 1–100. |
| `host(profile)` | Return locked KScript arguments for `local`, `dev`, `ci` or `prod`. The target profile is independent of the setup name. Sites use a host-enabled CLI and listen on loopback. |

A trusted runner must check missing names before starting, supply configuration and supervise services. On the host, a service runs its own long-lived entry script. The command starts the script once. Companion services must already be available. The setup records health and restart policies for a runtime to apply.

## Use the local and Docker job plans

```kscript
import "kscript/providers" as providers

let dev: providers.Development = providers.development("jobs/report.kscript", omit: ["batch"])
let image = "registry.example.org/acme/report@sha256:" + "a"->repeat(64)
let prod: providers.Deployment = providers.deployment("jobs/report.kscript", image)
assert(dev.provider == providers.Provider.local)
assert(prod.provider == providers.Provider.docker)
echo dev.argv
echo prod.argv
```

| Field | Development | Deployment |
| --- | --- | --- |
| `provider`, `environment` | `local`, `local` | `docker`, `prod` |
| `select` | Select target dependencies with optional omissions | Always omit `dev,local,ci` plus any extra labels |
| `build` | Absent | Compile a locked production executable named `worker` |
| `argv` | Run the locked script locally | Run the preloaded image once with a read-only root, no network, dropped capabilities and UID/GID 65532 |

Supply a reviewed, project-relative `.kscript` path of at most 240 characters. Separate directories with `/`. Image references require a dotted registry, repository path and `@sha256:` followed by 64 lowercase hexadecimal digits. The registry and repository together may use up to 255 characters. Tags, ports and credentials are excluded. Directory names, filename stems, registry labels, repository segments and omission labels each accept 1–63 lowercase ASCII letters, digits and interior hyphens. Both functions accept up to 32 extra labels in the optional `omit` string list. Duplicates are removed in first-seen order. Invalid values fail an assertion.

Keep the planner and each target profile in separate directories. Review the target's `kscript.dev.lock` for development and `kscript.lock` for production. Selection updates the target's `kscript.libs.lock`. A trusted caller must review the arguments and choose trusted executables. Preserve argument boundaries and never send printed plans to a shell.

For deployment, build on a host matching the target. Packaging the worker as the image entry point, verifying its provenance and loading the pinned image are separate release steps. The planner checks the digest format only. It cannot prove which executable an image contains.

Run `python3 -B tests/providers.py /path/to/kscript` from the repository root to check both backends, omissions, rejected inputs and the KScript commands in a temporary target project. With a host-enabled CLI the suite also sends a loopback request to the site. It never invokes Docker.
