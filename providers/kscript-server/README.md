# Docker Compose over SSH

[kscript/server](src/index.kscript) plans deployment of a published image by digest. The example only builds and checks a plan. Replace the host and image before use.

```kscript
import "kscript/server" as environment

let target = environment {
    name: "staging", host: "stage.example.org", folder: "/srv/shop",
    image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64),
    sitePort: 8080, health: "/health", secrets: ["APP_KEY"]
}
let plan = environment.deploy("staging", target)
```

Use `kscript lib add kscript/server` with a developer installation. For a CLI with environment discovery, put the import and the bare `environment { ... }` block in `environments/staging.kscript`. Leave out `let target =` and the last two lines. Check `kscript deploy --list`, lock the reviewed inputs with `kscript deploy --lock`, then review `kscript deploy --env staging --plan`. The selected name must match the block. Planning requires no permissions and never contacts the target.

## SSH and remote policy

The only executable in the plan is OpenSSH (`ssh`). The plan passes a fixed receiver path and supplies a bounded JSON request on stdin. It forwards no environment values, SSH agent or ports. The default SSH login is `ubuntu` on `port: 22`. Set `user` and `port` for a dedicated, unprivileged login. Use a lowercase DNS name or IPv4 address for `host`. SSH config files are disabled. On the caller, prepare the identity file `/etc/kscript/ssh/staging/identity` and a separately verified `/etc/kscript/ssh/staging/known_hosts` for this host and port. Use the matching environment directory for other names. The key must work in batch mode. Never embed a private key, host key text or credential in a block.

On Linux, review [the receiver](remote/receiver.py) from the same package revision and install it explicitly as a root-owned executable at `/usr/local/libexec/kscript-server` with Python 3.11+ at `/usr/bin/python3`. The library catalogue includes the planner only. Restrict the deployment key to this exact receiver as a forced command with forwarding and PTY disabled. Give the login a dedicated writable folder with trusted parents and no symlinks or group or other write access. Keep these paths stationary.

Configure one application per receiver using a root-owned, read-only `/etc/kscript/server.json`. Keep the file and its parent directory root-owned without group or other write permission. The policy must match all request settings. Only the action and image vary between deployments. Approve fully qualified images with a dotted registry, lowercase repository and an immutable SHA-256 digest. This sample digest is a placeholder.

```json
{
  "version": 1,
  "name": "staging",
  "folder": "/srv/shop",
  "sitePort": 8080,
  "health": "/health",
  "restart": "unless-stopped",
  "secrets": [
    "APP_KEY"
  ],
  "keep": 3,
  "wait": 60,
  "approved": [
    "registry.example.org/acme/shop@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  ]
}
```

The remote account needs access to `/usr/bin/docker` and a Compose plugin supporting `up --wait --wait-timeout`. Docker access is highly privileged. Use a dedicated project matching the environment name. Keep registry access in `/etc/kscript/docker` on the remote host. A deployment pulls the approved digest and supplies Compose JSON on stdin. The worker runs read-only as UID/GID 65532 with all capabilities dropped, `KSCRIPT_ENV=prod` and `restart: "unless-stopped"` by default. Other choices are `no`, `on-failure` and `always`.

For a site, only `127.0.0.1:sitePort` is published on the remote host. The image must accept connections on the container interface. A health check also needs `curl` and the endpoint on loopback inside the container.

## Recovery and limits

`sitePort` is the optional worker port, independent of the SSH port. Set `health` to an absolute HTTP path for a site check. Omit it to check only that the container runs. `wait` is the health budget in seconds (1–90, default 60). `keep` retains 1–32 successful identifiers in `.images.history`, newest first (default 3). The administrator manages image storage separately. Keep every retained identifier approved and available. Set `action: "rollback"` and omit `image` to activate the second entry with the same policy. This requires at least two entries.

The receiver serializes changes and attempts to restore the previous image if activation or health checks fail. On a first failure it attempts to stop the container. Inspect remote state after a timeout or failed recovery. `secrets` lists up to 64 approved variable names, generated once as random hex values in a private `.secret` file. Keep that list stable across releases. The receiver rejects unexpected names in the existing file. Values stay on the server.

Build and publish images separately. This adapter manages one prebuilt worker. It leaves auxiliary services, mounted files and registry credentials to the operator. No local shell, arbitrary remote scripts or upload hooks run. Only grant the trusted absolute SSH executable after reviewing the project, lock, plan, receiver and policy. Test from the repository root with `python3 -B providers/kscript-server/tests/check.py /path/to/kscript --native`. The VM and standalone checks run offline. Linux receiver tests use disposable files and mocked processes.

## Deploy from a run environment

Inside a [`kscript/run`](../../libraries/kscript-run/README.md) environment, `deploy(to: server(host: "stage.example.org", folder: "/srv/shop", image: pin))` lowers to `server.destination(setup: ...)` on a compiler with [F13](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f13--deploy-inside-the-environment-block). It takes the same settings as the registration without `name`. The setup supplies the name, and `sitePort` defaults to the site port. The plan matches a registration with the same settings. A child environment must repeat `deploy`.
