# Documentation site deployment

[kscript/docs-site](src/index.kscript) deploys a static site that is baked into a container image. It reuses [kscript/server](../kscript-server/README.md) for the SSH receiver, policy and recovery, and adds one thing: **the host, account, folder and image come only from environment variables read at deploy time**. Nothing about the destination is in `environments.kscript`, the plan or the lock.

```kscript
import "kscript/docs-site" as environment

let target = environment { name: "staging" }
let plan = environment.deploy("staging", target)
```

Install `kscript/docs-site` with a developer installation. For a CLI with environment discovery, put the import and the bare `environment { ... }` block in `environments.kscript`. A child takes `parent:` and keeps its port, health path and retention unless it sets its own: `environment { name: "production", parent: staging() }`, where `staging()` is a function that returns `environment.block(name: "staging")`.

## Variables

All six are required. A missing or empty value fails with `KS_DOCS_ENV_MISSING` before any connection. A value outside its alphabet fails with `KS_DOCS_ENV_INVALID`. There is no default host.

| Variable | Holds |
| --- | --- |
| `KSCRIPT_DOCS_HOST` | DNS name of the web host |
| `KSCRIPT_DOCS_USER` | Non-root SSH account |
| `KSCRIPT_DOCS_FOLDER` | Absolute project folder on the host |
| `KSCRIPT_DOCS_REGISTRY` | Registry host, such as `registry.example.org` |
| `KSCRIPT_DOCS_IMAGE` | Repository path, such as `team/site` |
| `KSCRIPT_DOCS_DIGEST` | `sha256:` and 64 lowercase hex digits, from the build |

`KSCRIPT_DOCS_DOMAIN` is not read by the deploy. Smoke tests and link checks use it.

## Run it

The plan lists the variable names and holds stand-ins instead of values. Review it, lock it, then run with one grant per variable and the trusted executable from [deploy/kscript-docs-deploy](deploy/kscript-docs-deploy). Install it root-owned, not group or world writable, as `kscript-docs-deploy`.

```sh
kscript deploy --env staging --plan
kscript deploy --lock
kscript deploy --env staging --locked --exec /usr/local/bin/kscript-docs-deploy \
  --pass-env KSCRIPT_DOCS_DIGEST --pass-env KSCRIPT_DOCS_FOLDER --pass-env KSCRIPT_DOCS_HOST \
  --pass-env KSCRIPT_DOCS_IMAGE --pass-env KSCRIPT_DOCS_REGISTRY --pass-env KSCRIPT_DOCS_USER
```

The executable checks that its arguments equal the reviewed `kscript/server` command, replaces the four stand-ins as whole values, and runs only `/usr/bin/ssh` with a cleared environment. Host keys are strict: the plan passes `StrictHostKeyChecking=yes`, ignores global known hosts and refuses host-key updates. Put the private key at `/etc/kscript/ssh/NAME/identity` and the expected host key at `/etc/kscript/ssh/NAME/known_hosts` on the machine that runs the deploy. A changed host key stops the connection.

## What the host still needs

Everything in [kscript/server](../kscript-server/README.md#ssh-and-remote-policy) applies. Install its receiver, a root-owned policy for each environment, and registry pull access. The policy `approved` list names each image digest exactly, so approve a new digest on the host before it is deployed. This package does not change that rule.

## Checks

`python3 -B providers/kscript-docs-site/tests/check.py /path/to/kscript` runs locked plans, the missing and invalid variable cases, denied grants and the executable against a fake `ssh`. No connection is made.
