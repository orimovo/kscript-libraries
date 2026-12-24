# Mailpit deployment plans

Install [kscript/service-plan](../../libraries/kscript-service-plan/README.md) and `kscript/mailpit` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available Mailpit image before applying the plan.

```kscript
import "kscript/mailpit" as environment

let target = environment { name: "staging", image: "registry.example.org/team/mailpit@sha256:" + "a"->repeat(64), keep: 200 }
let deployment = environment.deploy("staging", target)
let settings = environment.settings(target)
```

Use Mailpit to capture development messages. The default SMTP `port` is 1025 and the inbox `inboxPort` is 8025. Choose distinct ports. The image must support `/mailpit readyz`. The ephemeral inbox has a 64 MiB memory limit and retains `keep` messages (default 500, range 1–1000000). Avoid sensitive messages. Local processes can read the inbox.

`settings` returns the [`mail` settings](../../services/README.md#send-mail) of the provider, as `echo settings->toJson()` writes them for `kscript-services.json`. Then every mail of [kscript/mail](../../libraries/kscript-mail/README.md) ends in this inbox, without a password. `from: "shop@shop.test"` names the usual sender. Use `settings(target, local: false)` when the provider runs in the same container network.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the calls after the block. See the [shared contract](../../libraries/kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
