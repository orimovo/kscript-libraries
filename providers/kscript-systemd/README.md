# Systemd over SSH

[kscript/systemd](src/index.kscript) plans activation of an approved, staged KScript worker on Linux. The example only builds and checks a plan. Replace the host and release before use.

```kscript
import "kscript/systemd" as environment

let target = environment {
    name: "staging", host: "stage.example.org", folder: "/srv/shop",
    release: "0123456789ab", unit: "shop", memory: "256M",
    sitePort: 8080, health: "/health", secrets: ["APP_KEY"]
}
let plan = environment.deploy("staging", target)
```

Use `kscript lib add kscript/systemd` with a developer installation. For a CLI with environment discovery, put the import and the bare `environment { ... }` block in `environments/staging.kscript`. Leave out `let target =` and the last two lines. Check `kscript deploy --list`, lock the reviewed inputs with `kscript deploy --lock`, then review `kscript deploy --env staging --plan`. The selected name must match the block. Planning requires no permissions and never contacts the target.

## SSH and remote policy

The only executable in the plan is OpenSSH (`ssh`). The plan passes a fixed receiver path and supplies a bounded JSON request on stdin. It forwards no environment values, SSH agent or ports. The default SSH login is `ubuntu` on `port: 22`. Set `user` and `port` for a dedicated, unprivileged login. Use a lowercase DNS name or IPv4 address for `host`. SSH config files are disabled. On the caller, prepare the identity file `/etc/kscript/ssh/staging/identity` and a separately verified `/etc/kscript/ssh/staging/known_hosts` for this host and port. Use the matching environment directory for other names. The key must work in batch mode. Never embed a private key, host key text or credential in a block.

On Linux, review [the receiver](remote/receiver.py) from the same package revision and install it explicitly as a root-owned executable at `/usr/local/libexec/kscript-systemd` with Python 3.11+ at `/usr/bin/python3`. The library catalogue includes the planner only. Restrict the deployment key to this exact receiver as a forced command with forwarding and PTY disabled. Give the login a dedicated writable folder with trusted parents and no symlinks or group or other write access. Keep these paths stationary.

Configure one application per receiver using a root-owned, read-only `/etc/kscript/systemd.json`. Keep the file and its parent directory root-owned without group or other write permission. The policy must match all request settings. Only the action and release vary between deployments. For each release, provide a 12, 40 or 64 digit lowercase hexadecimal identifier and the expected SHA-256 digest of its executable. Replace both placeholders before use.

```json
{
  "version": 1,
  "name": "staging",
  "folder": "/srv/shop",
  "unit": "shop",
  "runAs": "kscript",
  "memory": "256M",
  "sitePort": 8080,
  "health": "/health",
  "restart": "on-failure",
  "secrets": [
    "APP_KEY"
  ],
  "keep": 3,
  "wait": 60,
  "approved": {
    "0123456789ab": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}
```

Prepare `/srv/shop/releases/<release>/worker` as a trusted, executable, standalone binary with its runtime dependencies. Keep releases immutable and inaccessible for writes by the service account. The receiver checks the digest of the candidate and any recovery worker before switching the `current` symlink. Provide the service account (`runAs`, default `kscript`) with access to traverse the folder and write only its `data/` directory. Use a folder outside locations hidden by `ProtectHome`.

Review the output of `/usr/local/libexec/kscript-systemd --print-unit` on the server. Install and enable it as `shop.service` for this example. `unit` defaults to the environment name. The generated service uses `KSCRIPT_ENV=prod`, `ProtectSystem=strict`, `PrivateTmp` and `NoNewPrivileges`. A site listens only on `127.0.0.1`. Optional `memory` sets `MemoryMax` in M or G. `restart` defaults to `on-failure` and accepts `no`, `always` or `unless-stopped` (mapped to `always`). Review and reinstall the unit after policy changes.

Grant the deployment account only noninteractive `/usr/bin/sudo` access to `/usr/bin/systemctl restart shop.service` and `/usr/bin/systemctl stop shop.service` for the chosen unit. Health checks use unprivileged `systemctl is-active` and optionally `/usr/bin/curl` on the remote host.

## Recovery and limits

`sitePort` is the optional worker port, independent of the SSH port. Set `health` to an absolute HTTP path for a site check. Omit it to check only that the service runs. `wait` is the health budget in seconds (1–90, default 60). `keep` retains 1–32 successful identifiers in `.releases.history`, newest first (default 3). The administrator manages release directories separately. Keep every retained identifier approved and available. Set `action: "rollback"` and omit `release` to activate the second entry with the same policy. This requires at least two entries.

The receiver serializes changes and attempts to restore the previous release if activation or health checks fail. On a first failure it attempts to stop the service. Inspect remote state after a timeout or failed recovery. `secrets` lists approved variable names, generated once as random hex values in a private `.secret` file. Keep that list stable across releases. The receiver rejects unexpected names in the existing file. Values stay on the server.

## Services beside the application

With `deploy(to: systemd(..))` in an environment block, what `provide(..)` names runs on the server too, each as a container with a unit of its own. The server needs Docker 28 or newer. Name every password that a service uses in `secrets:`, such as `secrets: ["DATABASE_PASSWORD"]`, so that the server makes it.

Add the `services` of the request to the policy as they are, after you have read them. `--print-unit` then prints the unit of each service too, under its file name. Install and enable them all, pull each image with `docker pull`, and let the deployment account run `sudo -n /usr/bin/systemctl start` for each service unit.

| | |
| --- | --- |
| What a unit holds | Names only. It calls the receiver, which reads the policy that root owns |
| Secrets | Files in `/run`, readable by the user of the container. None stands in a unit, a command or a variable |
| Root password | For MySQL and MariaDB, only the database gets `DATABASE_ROOT_PASSWORD`. The application's unit does not read it |
| Network | One of the application's own, `<unit>-private`, which the receiver makes. No other container is on it |
| Ports | On `127.0.0.1` of the server only |
| Data | A Docker volume `<unit>-<service>-data`. ⚠️ No backup is made of it |
| Containers | No root user, no capabilities, a read-only image unless the service says otherwise. At most 1024 processes and 30 MB of log each |
| A change of a service | Change the policy, then restart its unit. ⚠️ That restarts your application too. A deployment starts what does not run and restarts no service |

⚠️ No password changes by itself, see below. ⚠️ Whoever may use Docker on the server can do anything there, so give it to no other account.

## Change the database password

`action: "rotate"` gives the one PostgreSQL, MySQL or MariaDB beside the application a new `DATABASE_PASSWORD`. A deployment never does. It takes no `release`, and it needs `health:` on a page that asks the database, because that page decides whether the new password stays.

`--print-unit` prints one more unit, `<unit>.password.service`. Install it, and let the deployment account run `sudo -n /usr/bin/systemctl start` for it. It runs as root and changes the password inside the database. The database is not restarted, and your application is, once.

Connections that are already open stay open. After a password has leaked, restart the unit of the database as well, which restarts your application too. Whoever holds the deployment key can ask for this change, and with it for the restart of your application.

The server keeps the old password until the application is healthy with the new one. When it is not, the old one comes back, in the database too, and the request fails.

⚠️ A change that stops half way, for instance when the server restarts, leaves `.secret.next` in the folder. Until you run `rotate` again, your application may not reach its database, and a deployment or rollback is refused. Running it again puts both on the same password first, then changes it.

The other passwords do not change this way, the root password of MySQL and MariaDB included.

## A server set up before 0.5.1

Before 0.5.1, the application beside a MySQL or MariaDB was also given `DATABASE_ROOT_PASSWORD`. On each such server:

1. Replace `/usr/local/libexec/kscript-systemd` with [the receiver](remote/receiver.py) of this version.
2. Run `--print-unit`, install the application's unit again, then `systemctl daemon-reload` and restart it.
3. Set a new root password, which no deployment does. Make one with `openssl rand -hex 32`. Open the client with `docker exec -it <unit>-mysql mysql -u root -p`, or `<unit>-mariadb mariadb`, and give it the old value. `SELECT host FROM mysql.user WHERE user = 'root';` lists the accounts: run `ALTER USER 'root'@'<host>' IDENTIFIED BY '<new>';` for each.
4. Put the new value in the `DATABASE_ROOT_PASSWORD` line of `.secret` in the application's folder, keeping the owner and mode 0600, and restart the unit of the database.

## Variables with a value of their own

`variables: ["DATABASE_URL"]` names what you give the server yourself. Add the same list to the policy, and write the values as root in `/etc/kscript/systemd/staging.env`, with mode 0600:

```text
DATABASE_URL=postgres://...
```

The generated unit reads that file and starts the worker with `--read-env` for each name in `secrets` and `variables`, at most 16 together. Print, install and reload the unit again when a list changes. The receiver cannot read the file. A worker that misses a required setting does not start. With `health` set, the release before then comes back.

Build and stage the release separately. This adapter assumes a prepared host, account and unit. It leaves package installation, source transfers and runtime installation to the operator. No local shell, arbitrary remote scripts or upload hooks run. Only grant the trusted absolute SSH executable after reviewing the project, lock, plan, receiver and policy. Test from the repository root with `python3 -B providers/kscript-systemd/tests/check.py /path/to/kscript --native`. The VM and standalone checks run offline. Linux receiver tests use disposable files and mocked processes.

## Deploy from a run environment

Inside a [`kscript/run`](../../libraries/kscript-run/README.md) environment, `deploy(to: systemd(host: "stage.example.org", folder: "/srv/shop", release: "0123456789ab"))` lowers to `systemd.destination(setup: ...)` on a compiler with [F13](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f13--deploy-inside-the-environment-block). It takes the same settings as the registration without `name`. The setup supplies the name, and `sitePort` defaults to the site port. The plan matches a registration with the same settings. A child environment must repeat `deploy`.

This target sends no values. A block with `env(set:)`, or with an `env(require:)` name that is in neither `variables` nor `secrets`, is refused and the name is given. Put values that are no secret in `config({..})`, and build the worker with `--env staging`.
