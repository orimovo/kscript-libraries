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

`echo server.receiver(target)` prints the shell lines for these steps and for the policy below. It runs nothing and the lines hold no key or password. Read them before you run them on the server with `sudo`. They leave you two things: copy the receiver next to them, and add the public key. They stop, before they change anything, at a receiver or a policy that is there already and differs.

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

A target like the one above manages one prebuilt worker and nothing else. To build the image, join networks, mount folders or run companions, see [below](#build-and-run-a-whole-site). No local shell or arbitrary remote script runs. Only grant the trusted absolute SSH executable after reviewing the project, lock, plan, receiver and policy. Test from the repository root with `python3 -B providers/kscript-server/tests/check.py /path/to/kscript --native`. The VM and standalone checks run offline. Linux receiver tests use disposable files and mocked processes.

## Build and run a whole site

Any setting below turns the target into a container deployment. It needs the compiler release after 0.13.0, and version 2 of the policy on the server.

```kscript
import "kscript/server" as server

let target = server {
    name: "shop", folder: "/opt/shop", access: server.Access(),
    build: server.Build(
        repository: "ghcr.io/acme/shop", entry: "web.kscript", copy: {"/app/public": "public"},
        base: "docker.io/library/debian@sha256:" + "a"->repeat(64),
        compiler: {version: "0.14.0", sha256: "c"->repeat(64)}
    ),
    registry: server.Registry(), container: "shop-web", networks: ["edge"],
    volumes: {data: "/data"}, mounts: {"/srv/files": "files"}, memory: "1g",
    sitePort: 8080, health: "/health", variables: ["DATABASE_URL"], secrets: ["APP_KEY"]
}
let plan = server.deploy("shop", target)
let policy = server.policy(target)
```

| Setting | Meaning |
| --- | --- |
| `access` | Names of the variables with the host, private key and known hosts: `DEPLOY_HOST`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`. Leave out `host` |
| `build` | Builds an image from the folder in `DEPLOY_ROOT`, pushes it tagged with `DEPLOY_RELEASE`, and deploys the digest that the registry gave it |
| `build.entry`, `programs` | A site compiled to `/app/worker`, and programs compiled to `/app/bin/NAME`. `compiler` pins the release archive by SHA-256; its version is `X.Y.Z` or `X.Y.Z-rc.N`. Commit the production lock of each entry |
| `build.environment` | The environment that the programs are built for. In a `kscript/run` block it is the name of the block |
| `build.copy`, `folders`, `packages` | Files to copy (`{container path: project path}`), writable folders, Debian packages. `.env*`, `.secrets`, `.git` and `.kscript` never reach the image |
| `registry` | Names of the login variables, `GHCR_USER` and `GHCR_TOKEN`. The server pulls with its own read-only login in `/etc/kscript/docker`. `pull: true` sends this one instead, for the deployment only. ⚠️ Use that only with a token that cannot push |
| `services` | Companions: `{front: server.Container(...)}` with an image or a build of its own. See [a database](#a-database-beside-the-application) |
| `secretFiles` | Secrets that the application reads as a file. `KEY_FILE` holds the path. The server makes each one once |
| `container`, `networks` | A fixed container name, and networks that already exist on the server |
| `volumes`, `mounts` | `{volume: path}` to write, `{path: folder}` for a read-only folder below `folder` |
| `publish` | Off. `true` also publishes the port on 127.0.0.1 of the server |
| `variables` | Names of values that are sent with the deployment, only to the application. Kept on the server for a rollback, readable by the account |
| `values` | Values that are no secret: `{REGION_NAME: "Europe"}`. The plan shows them |
| `setAside` | Containers of an earlier tool that this one replaces. They are stopped and kept as `NAME-before-kscript`, and come back if the deployment fails, also after an interrupted one. One started with `--rm` is refused |

The application may read each name in `variables`, `values` and `secrets`, because the command of the image has `--read-env` for it. That is at most 16 names. Give `build.command` for another command. A server that ran an earlier plan needs the names of `values` in its policy too, so install the new `server.policy(target)`.

⚠️ Put `.env*` and `.secrets` in `.dockerignore`. The programs and the image hold nothing of them, but the files still go to the Docker machine that builds.

Containers run read-only with a writable `/tmp`, as a user that is not root, with no capabilities. An image needs `curl` for `health`. A compiled image has it.

`action: "rollback"` starts the release before. It needs only `name`, `folder` and the access. ⚠️ It uses the values of the last deployment.

If a deployment fails, the release before comes back with the containers, networks and mounts that it had, also when the policy has changed since. If that fails too, the application is down: look at the server.

### Save data

An application that uses `--service` needs the `kscript-services` program in its image, and its migrations.

```kscript
import "kscript/server" as server

let target = server {
    name: "shop", folder: "/srv/shop", access: server.Access(), registry: server.Registry(),
    sitePort: 8000, health: "/api/health", publish: true, volumes: {data: "/data"},
    build: server.Build(
        repository: "ghcr.io/acme/shop", entry: "main.kscript",
        programs: {migrate: "database/migrate.kscript"}, migrate: "migrate",
        base: "docker.io/library/debian@sha256:" + "a"->repeat(64),
        compiler: {version: "0.17.0", sha256: "c"->repeat(64)},
        services: server.Services(release: "catalog/576.1", sha256: "d"->repeat(64), stores: ["database"])
    )
}
```

| Setting | Meaning |
| --- | --- |
| `services.release`, `sha256` | The tag of a library catalogue, and the sum of its `kscript-services-linux-x64` (or `-arm64`). The build stops at another sum |
| `services.stores` | `database`, `identity` (the accounts of sign-in), `jobs` and `shared`, each a SQLite file in `/data`. That folder has to be a volume |
| `services.database`, `redis` | An address without a password: `postgresql://app@shop-database:5432/shop`, or the same with `mysql://` or `mariadb://` for the database. The password is the secret file `DATABASE_PASSWORD` or `REDIS_PASSWORD` |
| None of these | The configuration lies on the server: `mounts: {"/app/service/kscript-services.json": "kscript-services.json"}`. Write it there before the first deployment, for user 65532 with mode 0600 |
| `migrate` | One of `programs`. It runs before the application at each start, and a failure keeps the new release from starting |

- A password is refused in the image, as everybody who can pull it can read it. After `?` an address of a database takes `sslmode`, `connect_timeout` and `application_name`, and one of Redis nothing.
- ⚠️ A rollback starts the release before with the tables of the new one. No migration goes back by itself.
- ⚠️ No backup is made of the volume. `/data` holds what the application keeps, the accounts of sign-in too, so treat a backup that you make as a secret.
- `server.recipe(build, port: 8000, folders: ["/data"])` gives the Dockerfile, for [Docker on your own machine](../kscript-docker/README.md#build-on-this-machine). With `develop: true` it gives the one that [runs your project as it is](../kscript-docker/README.md#develop-in-a-container).

`kscript make deploy --to server` writes such a file for a project.

### A database beside the application

In a run environment, `provide(postgres, database: "shop")` is all of it. The same image, user and check run on the server, and `kscript-services` finds the address by itself. In full:

```kscript
import "kscript/server" as server

let target = server {
    name: "shop", folder: "/srv/shop", access: server.Access(), sitePort: 8080,
    image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64),
    services: {
        database: server.Container(
            image: "docker.io/library/postgres@sha256:" + "b"->repeat(64), user: "70:70",
            volumes: {data: "/var/lib/postgresql/data"}, temp: ["/run/postgresql"],
            variables: {POSTGRES_DB: "shop", POSTGRES_USER: "app"},
            secretFiles: {POSTGRES_PASSWORD_FILE: "DATABASE_PASSWORD"},
            ready: ["pg_isready", "-h", "127.0.0.1", "-U", "app"]
        )
    },
    secretFiles: ["DATABASE_PASSWORD"]
}
let plan = server.deploy("shop", target)
let policy = server.policy(target)
```

| Setting | Meaning |
| --- | --- |
| `variables` | Open values of this container. The plan shows them. A name that ends in `PASSWORD`, `SECRET`, `TOKEN` or `KEY` is refused |
| `secretFiles` | `{VARIABLE: "SECRET"}`: the variable holds the path `/run/secrets/SECRET` |
| `ready` | A command in the container. The application starts when it succeeds. Name an address such as `127.0.0.1`: PostgreSQL answers on its socket before it is set up |
| `command`, `temp` | Another command, and folders in memory |

- The address of a container is `NAME-CONTAINER`, here `shop-database`. No port is opened on the server.
- The server makes a missing secret once, 32 random bytes, in `FOLDER/.secrets/`. Only the containers that name it can read it. It is not in the plan, a label, a log or `docker inspect`, and stays the same through releases and rollbacks.
- For a secret that somebody gave you, write the file before the first deployment: `install -d -m 700 .secrets`, then the file with mode 0444. The receiver never changes a file that is there.
- ⚠️ To change the password of a database, change it in the database first (`ALTER ROLE app PASSWORD ..`), then in the file, and deploy.
- ⚠️ Install the new receiver first, then the new policy. An older one refuses these settings and leaves everything running.
- ⚠️ No backup is made of the volume.

### Upload files and run a task

```kscript
import "kscript/server" as server

let files = server {
    name: "shop", folder: "/opt/shop", access: server.Access(), action: "upload",
    upload: server.Upload(source: "dist", to: "files", versionVar: "SHOP_VERSION", task: "index")
}
let plan = server.deploy("shop", files)
```

This puts `dist` in `/opt/shop/files/VERSION` with `rsync`, then runs the task `index`. Other versions stay. Declare the task on the deployed target: `tasks: {index: server.Task(command: ["/app/bin/index"], writes: {"/files": "files"})}`. It runs in the deployed image with no network, as the server account, and can write only those folders. `action: "task", task: "index"` runs it alone.

A key that is tied to the receiver cannot also run `rsync`. Give uploads a second key and set `restricted: true` in `Upload`, for a key limited to the upload folder:

```text
command="/usr/bin/rrsync -wo -munge /opt/shop/files",restrict ssh-ed25519 …
```

⚠️ Do not mount a folder below an upload folder, or let a task write there. Whoever holds the upload key could put a link in its place, and Docker follows it at the next start. Mount the upload folder itself.

A task has five minutes. Without `versionVar` the folder is replaced, and files that are not in `source` are deleted, up to `maxDelete`.

### Policy

`server.policy(target)` prints the policy. Review it and install it as root in `/etc/kscript/server/NAME.json`, one file for each application, with the same ownership rules as above. The receiver refuses a request that differs from it in any setting. Policy fields that a request cannot see or change:

| Field | Meaning |
| --- | --- |
| `repositories` | Any digest in these repositories may be deployed. Who can push there decides what runs |
| `approved` | Exact digests, for images that are not built here |
| `registryLogin` | Whether a deployment may bring a registry login |
| `setAside`, `prune` | Containers it may move, and whether older images of its `repositories` are removed |

Every key names its application with `--name NAME` in its forced command: `command="/usr/local/libexec/kscript-server --name shop",restrict ssh-ed25519 …`. Such a key cannot use the version 1 policy, and a key without a name can use no other. When an image leaves `approved`, a rollback to it is refused.

⚠️ Whoever can change `mounts`, `networks` or `repositories` in the policy, or push to a repository in it, controls what runs on that server. Give each application its own repository.

Check with `python3 -B providers/kscript-server/tests/stack.py /path/to/kscript` and `python3 -B tests/deploy_steps.py /path/to/kscript`. Both use stand-ins for Docker, rsync and ssh.

## Deploy from a run environment

Inside a [`kscript/run`](../../libraries/kscript-run/README.md) environment, `deploy(to: server(host: "stage.example.org", folder: "/srv/shop", image: pin))` lowers to `server.destination(setup: ...)` on a compiler with [F13](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f13--deploy-inside-the-environment-block). It takes the same settings as the registration without `name`. The setup supplies the name, or `project:` does when the server knows it by another one, and `sitePort` defaults to the site port. What `provide(..)` and `service(..)` start runs beside the application. The plan matches a registration with the same settings. A child environment must repeat `deploy`.

| In the environment block | What reaches the app |
| --- | --- |
| `env(set: {REGION_NAME: "Europe"})` | The value, in a container deployment. A target with only `image:` stops the plan and names it |
| `env(require: ["DATABASE_URL"])` | Name it in `variables: ["DATABASE_URL"]`, or in `secrets:` if a random key will do. A name that is in neither place stops the plan |
| `config({..})` | Built into the programs of `build`, with a compiler from 0.17.0 |
