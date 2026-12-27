# Meilisearch deployment plans

Install [kscript/service-plan](../../libraries/kscript-service-plan/README.md) and `kscript/meilisearch` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available Meilisearch image before applying the plan.

```kscript
import "kscript/meilisearch" as environment

let target = environment { name: "staging", image: "registry.example.org/team/meilisearch@sha256:" + "a"->repeat(64), prefix: "shop_" }
let deployment = environment.deploy("staging", target)
let settings = environment.settings(target)
```

The published `port` defaults to 7700. The server runs in production mode with analytics disabled and persists indexes at `/meili_data`. Use a compatible image with curl for the `/health` probe. Supply a strong master key of at least 16 characters through `keyEnv` (default `MEILI_MASTER_KEY`).

`settings` gives the line of `kscript-services.json` that lets a program on this machine ask the server: its `origins`. The program gives [kscript/search-server](../../libraries/kscript-search-server/README.md) the address and the key. With `local: false` it gives nothing: `kscript-services` asks a server by name over HTTPS only. The index `prefix` of the environment accepts up to 128 ASCII letters, digits, hyphens or underscores. The planner leaves index creation and data import to your application.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the calls after the block. See the [shared contract](../../libraries/kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
