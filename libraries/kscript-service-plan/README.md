# Shared Compose plans for data services

Install `kscript/service-plan` alongside a [database](../../providers/kscript-postgres/README.md), [cache](../../providers/kscript-redis-provider/README.md), [search](../../providers/kscript-meilisearch/README.md), [object storage](../../providers/kscript-rustfs/README.md) or [development inbox](../../providers/kscript-mailpit/README.md) provider. The provider owns its `deploy` command. This shared library has no commands or host grants.

```kscript
import "kscript/service-plan" as plan

let image = "registry.example.org/team/postgres@sha256:" + "a"->repeat(64)
plan.check({name: "staging", image: image, port: 5432})
plan.database("shop", "app", "SHOP_PASSWORD")
```

## Review a plan

Install the helper first with `kscript lib add kscript/service-plan` using the default dependency labels, then add the provider. Run its example as a script to inspect the settings. With a CLI supporting automatic discovery, save the import and bare block in `environments/staging.kscript`. Check `kscript deploy --list`, lock the reviewed inputs with `kscript deploy --lock` and review `kscript deploy --env staging --plan` before granting execution. For each name in `required`, a trusted caller must supply a nonempty value and explicitly grant `--pass-env NAME`. Use a trusted Docker Compose installation and preinstall each reviewed image by digest. The example hashes are placeholders.

The provider chooses the health probe, container variables and storage path. `compose` emits JSON for standard input and separate arguments for Docker Compose. It binds published ports to IPv4 loopback. Its `up --detach --no-build --wait` action waits on the image's readiness command. Persistent volumes are scoped by project and service. Use a unique project name per installation and review who else can reach its network. Local processes can reach the published ports.

`check` validates a lowercase project name, image and port. The image needs a dotted registry, repository and lowercase SHA-256 digest. Each name segment allows 1–63 lowercase ASCII letters, digits and interior hyphens. Use ports 1–65535. Settings use the host port by default. Pass `local: false` to the provider's `settings` function for an application sharing the Compose network. Each settings map is data for your own application adapter. Resolve its `{env: "NAME"}` references separately.

`variable` accepts an uppercase ASCII letter followed by uppercase letters, digits or underscores, ending in `_PASSWORD` or `_KEY`, up to 128 characters. Docker and Compose control prefixes are reserved. Only the names enter the plan. Resolved secrets may appear in container metadata. Restrict access to the Docker daemon, logs and process listings.

From the repository root run `python3 -B libraries/kscript-service-plan/tests/plans.py /path/to/kscript`. This checks each example, settings, rendered JSON and invalid inputs without starting any services.
