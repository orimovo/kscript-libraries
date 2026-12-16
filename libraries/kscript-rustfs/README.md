# RustFS deployment plans

Install [kscript/service-plan](../kscript-service-plan/README.md) and `kscript/rustfs` in the planner. The example uses a placeholder digest. Replace it with a reviewed, locally available RustFS image before applying the plan.

```kscript
import "kscript/rustfs" as environment

let target = environment { name: "staging", image: "registry.example.org/team/rustfs@sha256:" + "a"->repeat(64), bucket: "invoices" }
assert(environment.deploy("staging", target).required == ["RUSTFS_ACCESS_KEY", "RUSTFS_SECRET_KEY"])
assert(environment.settings(target).storage.s3.bucket == "invoices")
```

`port` publishes the S3 API on 9000 and `console` publishes the web console on 9001 by default. Choose distinct ports. Set `keyEnv` and `secretEnv` to separate names for the access key and secret. They default to `RUSTFS_ACCESS_KEY` and `RUSTFS_SECRET_KEY`. Use an image with curl and a `/health` probe that can write to the named volume at `/data`.

`settings` returns an S3 endpoint, `us-east-1` region, credential references and a `bucket` (default `uploads`). Choose 3–63 lowercase letters, digits or interior hyphens. Your application must create the bucket if needed. A URL signed for the Compose hostname only works on that network.

`deploy` checks the selected name and returns the Docker Compose arguments and input. No credentials are read and no process runs. For automatic discovery, copy the import and bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the assertions. See the [shared contract](../kscript-service-plan/README.md) for grants, loopback ports, network settings and test commands.
