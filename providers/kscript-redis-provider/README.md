# Redis deployment plans

Install [kscript/service-plan](../../libraries/kscript-service-plan/README.md) and `kscript/redis-provider` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available Redis image before applying the plan.

```kscript
import "kscript/redis-provider" as environment

let target = environment { name: "staging", image: "registry.example.org/team/redis@sha256:" + "a"->repeat(64), sessions: false }
let deployment = environment.deploy("staging", target)
let settings = environment.settings(target)
```

The server uses append-only persistence on a named volume at `/data`. The image must supply `redis-server` and `redis-cli` with `-e` support. Change the published `port` from 6379 as needed.

`settings` supplies the Redis-compatible connection. The `cache`, `queue` and `sessions` switches each default to true. Turning a switch off leaves that application setting untouched. ⚠️ No KScript package reads these settings: they are for tools of your own, and the file below is what an application uses.

## Let the application use it

The plan never holds the password, so write the address yourself. It goes in the private [kscript-services.json](../../services/README.md#install-a-provider) of the application. From a container of the same network:

```json
{
  "privateNetwork": true,
  "redis": "redis://:PASSWORD@redis:6379",
  "jobs": "redis://:PASSWORD@redis:6379/1",
  "shared": {"url": "redis://:PASSWORD@redis:6379/2"}
}
```

From a program on the same machine use `redis://:PASSWORD@127.0.0.1:6379` with the published port, and leave out `privateNetwork`. `PASSWORD` is the value of `REDIS_PASSWORD`. `kscript-services check` says whether it works. Take only the lines that the application needs: [values](../../libraries/kscript-redis/README.md), [jobs](../../libraries/kscript-queue/README.md) or [shared state](../../libraries/kscript-shared/README.md).

`passwordEnv` defaults to `REDIS_PASSWORD`. Compose substitutes the password into the container command and the health client's environment. Restrict access to container metadata and processes. Set `passwordEnv: ""` only for fully isolated development where every local process and network peer is trusted.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the calls after the block. See the [shared contract](../../libraries/kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
