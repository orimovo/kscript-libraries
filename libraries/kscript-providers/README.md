# Development and deployment plans

[kscript/providers](src/index.kscript) returns argument lists for a local KScript job and a production Docker job. Planning is pure. It reads no files or environment variables, opens no sockets and launches no processes. There are no hooks, command overrides or implicit host grants.

## Try both plans offline

From the libraries repository root, copy the [example](../../examples/providers/plans.kscript) and package under one project root. Use a development shell with `KSCRIPT_ENV` unset. A standalone build needs rustc and a native linker.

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

Both runs print the same five lists. The image digest is illustrative. Docker and a target project are unnecessary to inspect the plans.

The [example manifest](../../examples/providers/kscript.json) labels the dependency `dev`, `ci` and `providers`. Any one of these omissions excludes the package. CI can use `kscript lib get --omit=local` and still import it. The developer labels also prevent production imports even without an omission. Keep these labels in consuming applications. The compiler enforces the restriction from the application manifest. The package itself has no access to the caller's environment.

## Use the plans

```kscript
import "kscript/providers" as providers

let dev: map = providers.development("jobs/report.kscript", omit: ["batch"])
let image = "registry.example.org/acme/report@sha256:" + "a"->repeat(64)
let prod: map = providers.deployment("jobs/report.kscript", image)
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

Run `python3 -B tests/providers.py /path/to/kscript` from the repository root to check both backends, omissions, rejected inputs and the KScript commands in a temporary target project. The test never invokes Docker.
