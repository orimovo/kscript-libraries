# RustFS deployment plans

Install [kscript/service-plan](../../libraries/kscript-service-plan/README.md) and `kscript/rustfs` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available RustFS image before applying the plan.

```kscript
import "kscript/rustfs" as environment

let target = environment { name: "staging", image: "registry.example.org/team/rustfs@sha256:" + "a"->repeat(64), bucket: "invoices" }
let deployment = environment.deploy("staging", target)
let settings = environment.settings(target)
```

`port` publishes the S3 API on 9000 and `console` publishes the web console on 9001 by default. Choose distinct ports. Set `keyEnv` and `secretEnv` to separate names for the access key and secret. They default to `RUSTFS_ACCESS_KEY` and `RUSTFS_SECRET_KEY`. Use an image with curl and a `/health` probe that can write to the named volume at `/data`.

`settings` gives the `buckets` entry `files` of `kscript-services.json`, with the `us-east-1` region. Write the access key over `ACCESS_KEY_ID`, and the secret over `SECRET_ACCESS_KEY` or name a `secretFile`. With `local: false` it gives nothing: `kscript-services` asks a server by name over HTTPS only. The `bucket` of the environment defaults to `uploads`. Choose 3–63 lowercase letters, digits or interior hyphens. Your application must create the bucket if needed. A URL signed for the Compose hostname only works on that network.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the calls after the block. See the [shared contract](../../libraries/kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
