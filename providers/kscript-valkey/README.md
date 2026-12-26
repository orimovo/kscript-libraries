# Valkey deployment plans

Install [kscript/service-plan](../../libraries/kscript-service-plan/README.md) and `kscript/valkey` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available Valkey image before applying the plan.

```kscript
import "kscript/valkey" as environment

let target = environment { name: "staging", image: "registry.example.org/team/valkey@sha256:" + "a"->repeat(64) }
let deployment = environment.deploy("staging", target)
let settings = environment.settings(target)
```

The server uses append-only persistence on a named volume at `/data`. The image must supply `valkey-server` and `valkey-cli` with `-e` support. Change the published `port` from 6379 as needed.

`settings` gives the lines of `kscript-services.json` that use this server. The `queue` switch adds `jobs`, and `cache` adds `shared`. Both are on unless you turn them off. Sign-in sessions do not go to this server.

## Let the application use it

```kscript fragment
echo environment.settings(target, local: false)->toJson(pretty: true)
echo environment.tlsNote()
```

Put the lines in the private [kscript-services.json](../../services/README.md#install-a-provider) of the application, and write the password where `PASSWORD` stands. The plan never holds it. From a container of the same network, the first line prints:

```json
{
  "redis": "valkeys://:PASSWORD@valkey:6379",
  "jobs": "valkeys://:PASSWORD@valkey:6379/1",
  "shared": {"url": "valkeys://:PASSWORD@valkey:6379/2"}
}
```

The plan has no TLS: without TLS on a private network, write `valkey://` and add `privateNetwork: true` yourself, which also lets PostgreSQL connect without TLS on private addresses.

⚠️ So the `valkeys://` lines work only with TLS of your own in front of the server ([a certificate of your own authority](../../services/README.md#redis-or-valkey) needs naming). `privateNetwork` allows every other Redis or Valkey address of the application without TLS too.

With `local: true`, the default, the address is `valkey://:PASSWORD@127.0.0.1:6379` with the published port, for a program on the same machine. `PASSWORD` is the value of `VALKEY_PASSWORD`. `kscript-services check` says whether it works. Take only the lines that the application needs: [values](../../libraries/kscript-redis/README.md), [jobs](../../libraries/kscript-queue/README.md) or [shared state](../../libraries/kscript-shared/README.md).

`passwordEnv` defaults to `VALKEY_PASSWORD`. Compose substitutes the password into the container command and the health client's environment. Restrict access to container metadata and processes. Set `passwordEnv: ""` only for fully isolated development where every local process and network peer is trusted.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the calls after the block. See the [shared contract](../../libraries/kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
