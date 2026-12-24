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
