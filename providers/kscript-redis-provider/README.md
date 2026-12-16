# Redis deployment plans

Install [kscript/service-plan](../../libraries/kscript-service-plan/README.md) and `kscript/redis-provider` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available Redis image before applying the plan.

```kscript
import "kscript/redis-provider" as environment

let target = environment { name: "staging", image: "registry.example.org/team/redis@sha256:" + "a"->repeat(64), sessions: false }
let deployment = environment.deploy("staging", target)
let settings = environment.settings(target)
```

The server uses append-only persistence on a named volume at `/data`. The image must supply `redis-server` and `redis-cli` with `-e` support. Change the published `port` from 6379 as needed. Use the [Redis client](../../libraries/kscript-redis/README.md) separately for application requests.

`settings` supplies the Redis-compatible connection. The `cache`, `queue` and `sessions` switches each default to true. Turning a switch off leaves that application setting untouched.

`passwordEnv` defaults to `REDIS_PASSWORD`. Compose substitutes the password into the container command and the health client's environment. Restrict access to container metadata and processes. Set `passwordEnv: ""` only for fully isolated development where every local process and network peer is trusted.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the calls after the block. See the [shared contract](../../libraries/kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
