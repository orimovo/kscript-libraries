# Fly deployment plans

[kscript/fly](src/index.kscript) prepares a [flyctl deploy](https://fly.io/docs/flyctl/deploy/) call and renders its TOML in memory. The package has no host grants. The app and digest below are placeholders.

```kscript
import "kscript/fly" as environment

let target = environment {
    name: "staging", app: "acme-shop-stage", region: "lhr",
    image: "registry.fly.io/acme-shop-stage@sha256:" + "a"->repeat(64),
    health: "/up", volume: "shop_data"
}
let plan = environment.deploy("staging", target)
```

## Deploy an existing app

Use a developer CLI and catalogue with this package and environment discovery. Install with `kscript lib add kscript/fly`. To register a target in `environments.kscript` or `environments/staging.kscript`, keep the import and standalone `environment { ... }` block from the example. Remove the assignment and subsequent statements. Run `kscript deploy --list`, review `kscript deploy --env staging --plan` and lock the reviewed inputs with `kscript deploy --lock`.

Execution needs a trusted absolute `flyctl` path via `--exec` on Linux. The CLI [reads the TOML file](https://github.com/superfly/flyctl/blob/master/internal/appconfig/serde.go) through `/dev/stdin`. Grant `--pass-env FLY_API_TOKEN` for a scoped deploy token and `--pass-env FLY_CONFIG_DIR` for a private, writable, absolute [state directory](https://github.com/superfly/flyctl/blob/master/helpers/config.go). Only the names enter the plan. Configure app secrets on Fly first. Publish a reviewed image with a dotted registry and lowercase repository, pinned by a 64-digit lowercase SHA-256 digest. Review the target app, machine sizes, volumes and costs before execution.

- The [generated configuration](https://fly.io/docs/reference/configuration/) uses the production KScript profile. Supply a three-letter `region` if needed. Sites default to port 8080, HTTPS redirection and one shared CPU with `512mb` of memory. Use `port: null` for a background worker. A site can use a GET `health` path with `every` and `timeout` in seconds. The worker must listen on a reachable interface.
- `machines` sets the minimum running count for sites. Setting `stopWhenIdle` enables autostop with a minimum of zero. One machine disables creation of a spare. Scale existing fleets separately. A named `volume` requires a region and mounts at `/var/lib/kscript`. Its initial `volumeSize` defaults to 1 GB. Check existing volume availability and use rolling or immediate updates with volumes.
- `strategy` defaults to rolling and also supports immediate, bluegreen and canary. `wait` is the per-machine timeout in seconds, default 120. The host has its own overall deadline. The command skips release hooks and new public IP allocation. Provision networking separately.
- App creation, image builds, secret generation and automatic recovery remain separate. To request an explicit rollback, select `action: "rollback"` with the reviewed previous image digest and configuration. Use a flyctl version supporting `--rollback`.

Run `python3 -B providers/kscript-fly/tests/plans.py /path/to/kscript` from the repository root with Python 3.11 or newer. The offline tests check TOML, arguments, rejected inputs and standalone output. Live Fly operations remain unverified.

## Deploy from a run environment

Inside a [`kscript/run`](../../libraries/kscript-run/README.md) environment, `deploy(to: fly(app: "acme-shop-stage", image: pin))` lowers to `fly.destination(setup: ...)` on a compiler with [F13](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f13--deploy-inside-the-environment-block). It takes the same settings as the registration without `name`. The setup supplies the name, and `port` defaults to the site port. The plan matches a registration with the same settings. A child environment must repeat `deploy`.

| In the environment block | What reaches the app |
| --- | --- |
| `env(set: {REGION_NAME: "Europe"})` | The value, in `[env]` of the configuration. The plan shows it, so never put a secret here |
| `env(require: ["DATABASE_URL"])` | Set it with `fly secrets set`, then name it in `secrets: ["DATABASE_URL"]`. A name that is in neither place stops the plan |

A registration takes `variables: {REGION_NAME: "Europe"}` and `secrets:` itself.

A KScript program reads a variable only when its command allows the name. Write the command of the image as `command: ["/app/shop", "--serve", "--listen-public", "0.0.0.0:8080"]`, and the plan adds `--read-env NAME` for each of these names, at most 16. Without `command` the image starts as it is, so allow the names there.

## Services beside the application

With `run(in: environment.docker)`, what `provide(..)` and `service(..)` name gets a Fly app of its own, `APP-NAME`, deployed before your application. It has a volume for its data and no public address. Create each app once, and create your application and its services on one private network of their own, so that no other app of your organisation can reach them:

```
fly apps create acme-shop-stage --network acme-shop-stage
fly apps create acme-shop-stage-postgres --network acme-shop-stage
```

An app cannot change its network later, so an app that you made without one has to be made again. The services need a `region`.

The application asks for a service by name, so tell it where each one is with `config(..)`, before you build the image:

```
provide([environment.postgres], database: "shop")
config({database: "postgres://app@acme-shop-stage-postgres.internal:5432/shop"})
```

The plan stops until each service of `provide` is named this way. `redis` and `valkey` take `redis`, MailPit takes `mail.mailers.mailpit.host`, and Meilisearch takes `origins`.

Give `FLY_API_TOKEN` a token of the organisation that holds these apps, made with `fly tokens create org`, and not your personal token, which may do everything that you may. One deploy token, made with `fly tokens create deploy`, covers one app only, so one does not do for services. An organisation that holds this application alone keeps its token narrow. `flyctl` splits `FLY_API_TOKEN` at commas, so a deploy token of each app, joined with commas, may keep the rights narrower still. Fly's documentation does not say that this works, and it was not tried.

Set passwords as Fly secrets on each app that reads them, the service's and yours, before you deploy. A secret that reaches a file holds base64: `printf 'DATABASE_PASSWORD=%s\n' "$(printf %s "$value" | base64 -w0)" | fly secrets import --app acme-shop-stage-postgres`. The files are `DATABASE_PASSWORD`, `DATABASE_ROOT_PASSWORD`, `REDIS_PASSWORD`, `VALKEY_PASSWORD` and `MEILI_MASTER_KEY` on a service, and the database and Redis passwords on your application. `printf` is built into the shell, so the value is in no process list.

`services: {postgres: {memory: "1gb", volumeSize: 10}}` changes a service from `512mb` and 1 GB.

- ⚠️ On the default network, every app in your Fly organisation can reach a service. MailPit has no password.
- ⚠️ Fly sets who may read a secret file in a machine. There is no setting for it here.
- ⚠️ A volume is on one machine and has no copy. Back the data up.
- ⚠️ A rollback deploys your application alone.
- Fly runs each image as its own user, and offers no read-only file system or readiness check here. A `user:` on a service of your own stops the plan.
- `rustFs` does not run on Fly. Its image cannot write the volume there.

The plans are checked, and the images were started with Docker as Fly starts them. Nothing was deployed to Fly. Two things to try on your first deployment, both untested:

- Your application reaches each service by its `.internal` name over the private network, MailPit and Meilisearch included.
- Each service reads its password file in the machine, and stops if it cannot.

## Build and push in the same plan

In a `kscript/run` environment, name what to build in place of the image. Add `kscript lib add kscript/server`, whose [build settings](../kscript-server/README.md) these are:

```
import "kscript/server" as images

deploy(to: fly(..., registry: images.Registry(),
    build: images.Build(repository: "registry.fly.io/acme-shop-stage", base: BASE_PINNED_BY_DIGEST,
        entry: "web.kscript", compiler: {version: "0.18.0", sha256: ZIP_SHA256})))
```

The plan builds the image with Docker, pushes it and then deploys the digest that the registry gave it. Run it with `--exec` for `docker` and `flyctl`, and grant each name in `passEnv`. `DEPLOY_ROOT` is the folder of your project and `DEPLOY_RELEASE` the tag. A rollback takes `image:`.


The push needs a token in a variable of its own: `images.Registry(userVar: "FLY_REGISTRY_USER", tokenVar: "FLY_REGISTRY_TOKEN")`, with any user name. A variable that is passed to `flyctl` cannot also be a value of the plan, so `FLY_API_TOKEN` does not do. Nothing was pushed to Fly to check this.
