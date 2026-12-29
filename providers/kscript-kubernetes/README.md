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

## Services of `provide(..)`

```text
environment production {
    run(as: site, entry: "web.kscript", port: 8080, in: environment.docker)
    provide(postgres, database: "shop")
    deploy(to: kubernetes(image: pin, context: "prod", namespace: "shop", secrets: ["DATABASE_PASSWORD"]))
}
```

`in: environment.docker` lets the application find each service by its name. Build its image with `--env production`.

Make the Secret of the app yourself, once, with every name that the application and its services read. Keep the file out of Git.

```sh
kubectl --context prod --namespace shop create secret generic shop-secrets --from-env-file=secrets.env
```

The plan then has two steps, or three with `pullSecret`. The first ones only read: a Secret, or a name in it, that is not there stops the plan before anything changes. The error gives the number of the step, and `kscript deploy --env production --plan` shows the Secret that each step reads. The account of `KUBECONFIG` needs `get` on those Secrets.

⚠️ Do not run a failed `get secret` command by hand where others can read the screen or a log: for a name that is not there, `kubectl` prints the whole Secret, encoded in base64, which is not encryption. To see only the names, run `kubectl describe secret shop-secrets` with the same context and namespace.

| Each service gets | So that |
| --- | --- |
| With data, a StatefulSet with one replica | Two copies never open the same data, also after a pod is deleted or evicted. Never force the removal of a pod |
| Without data, a Deployment with one replica | It is replaced by stopping it first |
| A NetworkPolicy | Only the pods of the application reach it. ⚠️ A cluster whose network plugin has no NetworkPolicy ignores it, and then every pod in the cluster can |
| A Service with the name of the service | The application finds it |
| A 1 GiB claim for its data | No plan deletes or replaces it. Delete it yourself when the data is no longer wanted |

- ⚠️ The names are those of the services, such as `postgres`. Give each application that provides services a namespace of its own. `namespace: "default"`, also when nothing is written, stops the plan.
- A service with data that never became ready can stay as it is after a corrected deploy. Delete its pod, such as `postgres-0`.
- A companion of `services:` with data is a Deployment. Delete it before you `provide` a service of the same name, or both open the claim.
- The data folder of MySQL and MariaDB is a folder `data` on the claim, and PostgreSQL keeps its files in `pgdata`.
- A new value in the Secret does not change the password of a database that has its data already.
- A service of `service(..)` still stops the plan. Run it elsewhere.
- To reach Mailpit: `kubectl --context prod --namespace shop port-forward service/mailpit 8025`.

Run `python3 -B providers/kscript-kubernetes/tests/plans.py /path/to/kscript` from the repository root. The offline tests inspect JSON, arguments, rejected inputs and standalone output. Live cluster behavior remains unverified.

## Deploy from a run environment

Inside a [`kscript/run`](../../libraries/kscript-run/README.md) environment, `deploy(to: kubernetes(image: pin, context: "test-cluster"))` lowers to `kubernetes.destination(setup: ...)` on a compiler with [F13](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f13--deploy-inside-the-environment-block). It takes the same settings as the registration without `name`. The setup supplies the name, and `port` defaults to the site port, otherwise 8080. The plan matches a registration with the same settings. A child environment must repeat `deploy`.

| In the environment block | What reaches the app |
| --- | --- |
| `env(set: {REGION_NAME: "Europe"})` | The value, in the Deployment. The plan shows it, so never put a secret here |
| `env(require: ["DATABASE_URL"])` | Put it in the Secret of the app and name it in `secrets: ["DATABASE_URL"]`. A name that is in neither place stops the plan |

A registration takes `variables: {REGION_NAME: "Europe"}` itself.

A KScript program reads a variable only when its command allows the name. Write the command of the image as `command: ["/app/shop", "--serve", "--listen-public", "0.0.0.0:8080"]`, and the plan adds `--read-env NAME` for each of these names, at most 16. Without `command` the image starts as it is, so allow the names there.

## Build and push in the same plan

In a `kscript/run` environment, name what to build in place of the image. Add `kscript lib add kscript/server`, whose [build settings](../kscript-server/README.md) these are:

```
import "kscript/server" as images

deploy(to: kubernetes(..., registry: images.Registry(),
    build: images.Build(repository: "ghcr.io/acme/shop", base: BASE_PINNED_BY_DIGEST,
        entry: "web.kscript", compiler: {version: "0.18.0", sha256: ZIP_SHA256})))
```

The plan builds the image with Docker, pushes it and then deploys the digest that the registry gave it. Run it with `--exec` for `docker` and `kubectl`, and grant each name in `passEnv`. `DEPLOY_ROOT` is the folder of your project and `DEPLOY_RELEASE` the tag. A rollback takes `image:`.


`images.Registry()` logs in with `GHCR_USER` and `GHCR_TOKEN`. The cluster pulls with its own right: name a `pullSecret:` for a registry that is not open.
