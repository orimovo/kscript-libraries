# Kubernetes deployment plans

[kscript/kubernetes](src/index.kscript) prepares a [kubectl apply](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_apply/) command with a JSON List on standard input. The package has no host grants. The names and digest below are placeholders.

```kscript
import "kscript/kubernetes" as environment

let target = environment {
    name: "staging", context: "test-cluster", namespace: "acme-stage", app: "shop",
    image: "ghcr.io/acme/shop@sha256:" + "b"->repeat(64),
    host: "shop.example.org", tlsSecret: "shop-tls", health: "/up",
    secrets: ["APP_KEY"], memory: "256Mi", cpu: "500m"
}
let plan = environment.deploy("staging", target)
```

## Apply a reviewed plan

Use a developer CLI and catalogue with this package and environment discovery. Install with `kscript lib add kscript/kubernetes`. To register a target in `environments.kscript` or `environments/staging.kscript`, keep the import and standalone `environment { ... }` block from the example. Remove the assignment and subsequent statements. Run `kscript deploy --list`, review `kscript deploy --env staging --plan` and lock reviewed inputs with `kscript deploy --lock`.

Execution needs a trusted absolute `kubectl` path via `--exec` and `--pass-env KUBECONFIG` pointing to a trusted absolute configuration file. Review any credential plugins in it. The child receives a cleared environment with only that grant. Set an explicit context and use credentials scoped to an existing namespace. The namespace defaults to `default`. Review all resource names for conflicts. Applying several resources can succeed only partially.

- Publish reviewed images with a dotted registry and lowercase repository, pinned by 64 lowercase SHA-256 hex digits. Use images configured with a numeric non-root user and a read-only root filesystem. The app runs with `KSCRIPT_ENV=prod` and ephemeral storage under `/var/lib/kscript` and `/tmp`. All pods drop capabilities and disable automatic service account token mounting.
- `app` defaults to the target name. Its Deployment uses two replicas and keeps three previous revisions by default. The Service maps port 80 to the worker port, default 8080. The worker must listen on a reachable interface. Optional GET probes use `health`, `every`, `timeout` and `tries`. Times are seconds. Memory accepts positive integers with Ki, Mi or Gi units, or Docker-style k, m or g. CPU accepts whole cores or millicores such as `500m`.
- `host` adds an Ingress with optional `ingressClass` and `tlsSecret`. Prepare an ingress controller, DNS and the certificate separately. Reference an existing registry Secret with `pullSecret`. Each key in `secrets` reads the matching key from the existing Secret named after the app with suffix `-secrets`. Give a value that is no secret in `variables`. The planner accepts no credential values.
- For companions, pass `services` as a map keyed by Service name. Each entry requires a pinned `image` and one TCP `port`. Optional `memory` sets a limit. A `data` path under `/var/lib/` requests a 1 GiB ReadWriteOnce claim. Ensure the storage class and volume permissions support the image. Each companion runs one replica with a TCP readiness probe. Custom shell probes, commands and project file mounts are excluded.
- The default action applies manifests. `wait` sets the Deployment progress deadline in seconds, default 120. Use a separately reviewed block with `action: "status"` to wait for the app rollout, or `action: "rollback"` to undo its previous revision. Undo affects the app Deployment only. Image builds, registry pushes, namespace and secret creation, pruning and automatic rollback remain separate.

Run `python3 -B providers/kscript-kubernetes/tests/plans.py /path/to/kscript` from the repository root. The offline tests inspect JSON, arguments, rejected inputs and standalone output. Live cluster behavior remains unverified.

## Deploy from a run environment

Inside a [`kscript/run`](../../libraries/kscript-run/README.md) environment, `deploy(to: kubernetes(image: pin, context: "test-cluster"))` lowers to `kubernetes.destination(setup: ...)` on a compiler with [F13](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f13--deploy-inside-the-environment-block). It takes the same settings as the registration without `name`. The setup supplies the name, and `port` defaults to the site port, otherwise 8080. The plan matches a registration with the same settings. A child environment must repeat `deploy`.

| In the environment block | What reaches the app |
| --- | --- |
| `env(set: {REGION_NAME: "Europe"})` | The value, in the Deployment. The plan shows it, so never put a secret here |
| `env(require: ["DATABASE_URL"])` | Put it in the Secret of the app and name it in `secrets: ["DATABASE_URL"]`. A name that is in neither place stops the plan |

A registration takes `variables: {REGION_NAME: "Europe"}` itself.

A KScript program reads a variable only when its command allows the name. Write the command of the image as `command: ["/app/shop", "--serve", "--listen-public", "0.0.0.0:8080"]`, and the plan adds `--read-env NAME` for each of these names, at most 16. Without `command` the image starts as it is, so allow the names there.
