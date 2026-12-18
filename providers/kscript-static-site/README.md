# Static site upload

[kscript/static-site](src/index.kscript) uploads a built static site to a server with one `rsync` command over SSH. It builds no image and needs no registry or receiver.

```kscript
import "kscript/static-site" as environment

let target = environment {
    name: "staging", source: "target/site", rootVar: "SITE_ROOT", folder: "/opt/example/site",
    hostVar: "DROPLET_HOST", keyVar: "DROPLET_SSH_KEY", knownHostsVar: "DROPLET_KNOWN_HOSTS"
}
let plan = environment.deploy("staging", target)
```

For `kscript deploy`, put the import and the bare `environment { ... }` block in `environments.kscript`.

## Run it

Build the site first. Then review the plan, lock it and grant each variable and `rsync` by path.

```sh
kscript deploy --env staging --plan
kscript deploy --lock
kscript deploy --env staging --locked --exec /usr/bin/rsync \
  --pass-env SITE_ROOT --pass-env DROPLET_HOST --pass-env DROPLET_SSH_KEY --pass-env DROPLET_KNOWN_HOSTS
```

The plan holds variable names, never values. The host must be a DNS name or IPv4 address and the root an absolute folder, or nothing runs. This needs a CLI with `${host:…}` and `${dir:…}` values. Older ones refuse the plan. The key and known hosts are written to private temporary files for the length of the command. Host key checking is strict.

| Setting | Default | Meaning |
| --- | --- | --- |
| `source` | required | Folder to upload, below the project root. No `..` |
| `rootVar` | `DEPLOY_ROOT` | Variable holding the absolute path of the project root, for example `SITE_ROOT="$PWD"` |
| `folder` | required | Remote folder, at least three levels deep. Files not in `source` are deleted |
| `user`, `port` | `ubuntu`, 22 | SSH account (not root) and port |
| `hostVar`, `keyVar`, `knownHostsVar` | `DEPLOY_HOST`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS` | Variable names |
| `maxDelete` | 2000, at least 1 | `rsync` stops deleting past this many files and the deploy fails |

## Limits

* `source` must hold `index.html`. Without it the command fails and nothing is deleted. The check is by name only: an `index.html` that is empty, partly written, a symbolic link or a folder passes, and files still get deleted. Deploy only after the build succeeds.
* Dotfiles are neither uploaded nor deleted, including `.well-known`.
* A `source` folder that is itself a symbolic link is followed.
* Deploy with GNU rsync. macOS `openrsync` refuses the plan's `--no-inc-recursive` flag, so nothing is copied.
* Both machines need `rsync`. The plan uses `/usr/bin/ssh`. Tested with a stand-in for `ssh`, never a live host.
* The web server is not managed. Point it at `folder` yourself.
* Updated files move into place at the end of the transfer, one at a time. The switch is not atomic.
* There is no rollback action. Deploy the previous build again.
* The command has five minutes.
* The account can do whatever its key allows. To limit it, restrict the key on the server with `rrsync`.

`python3 -B providers/kscript-static-site/tests/check.py /path/to/kscript` checks plans, refusals, grants and a real local `rsync` run.
