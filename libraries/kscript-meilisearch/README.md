# Meilisearch deployment plans

Install [kscript/service-plan](../kscript-service-plan/README.md) and `kscript/meilisearch` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available Meilisearch image before applying the plan.

```kscript
import "kscript/meilisearch" as environment

let target = environment { name: "staging", image: "registry.example.org/team/meilisearch@sha256:" + "a"->repeat(64), prefix: "shop_" }
assert(environment.deploy("staging", target).required == ["MEILI_MASTER_KEY"])
assert(environment.settings(target).search.prefix == "shop_")
```

The published `port` defaults to 7700. The server runs in production mode with analytics disabled and persists indexes at `/meili_data`. Use a compatible image with curl for the `/health` probe. Supply a strong master key of at least 16 characters through `keyEnv` (default `MEILI_MASTER_KEY`).

`settings` returns the search driver, URL and key reference. Its optional index `prefix` accepts up to 128 ASCII letters, digits, hyphens or underscores. The planner leaves index creation and data import to your application.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the assertions. See the [shared contract](../kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
