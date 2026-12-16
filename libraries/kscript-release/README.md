# Recover a Docker Compose site

`kscript/release` pairs a candidate site image with the last known good image. The [Docker package](../../providers/kscript-docker/README.md) supplies `deploy`. This package adds `rollback` with the same environment selector, plan format and explicit execution grants. Neither command runs during installation.

## Prepare both plans

Use a developer CLI with the preview catalogue in a dedicated project directory. Keep the default developer labels on all three packages. The [example](../../tests/delivery-environments.kscript) uses placeholder digests and a worker that serves a build identifier at `/health`.

```sh
kscript lib add kscript/providers
kscript lib add kscript/docker
kscript lib add kscript/release@rc
```

Save this as `environments.kscript`.

```kscript
import "kscript/providers" as providers
import "kscript/docker" as docker
import "kscript/release" as release

export fn rollout(name: string): release.Rollout {
    if name != "stage" => throw Environment "Expected the staging environment"
    let repo = "registry.example.org/team/site@sha256:"
    let next: release.Build = {image: repo + "b"->repeat(64), marker: "build-2"}
    let last: release.Build = {image: repo + "a"->repeat(64), marker: "build-1"}
    let site = providers.setup(name)->run("site", "web.kscript", port: 8081)->env(["APP_KEY"])
    return release.rollout(site, next, last, attempts: 2)
}

export fn environment(name: string): docker.Environment => release.target(rollout(name))
```

```sh
kscript lock environments.kscript --env ci
kscript deploy --env stage --plan
kscript rollback --env stage --plan
```

Check both plans before applying either one. The site name must match the selector. Supply two distinct immutable SHA-256 digests from the same repository and distinct nonblank health markers of at most 256 characters. Both images must already be trusted and present on the destination. A single site definition fixes the Compose project, support services, port, environment names and health settings across the switch. A rollback changes only the worker image. Arrange compatible database migrations and backups separately.

After reviewing the editable entry, dependency lock and target, a trusted operator can apply a plan by replacing `--plan` with `--exec /absolute/path/to/docker --pass-env APP_KEY`. Grant every required variable individually. Keep secrets out of the plan. The CLI passes Compose JSON on standard input and waits for the command exit. A failure can leave a partially applied change. Check the actual target before taking recovery action.

## Verify the active build

Keep HTTP access in a separate CI project. Copy the same reviewed `environments.kscript` and install the three planning packages there. Also install `kscript/http@rc`, `kscript/service@rc` and `kscript/client@rc` in that order. Add `"service": true` to the `kscript/client` dependency and run `kscript lib get`. Configure the [HTTP client provider](../kscript-client/README.md) for the exact loopback origin, for example `{"origins":["http://127.0.0.1:8081"]}`. Keep that grant out of the command planner.

```kscript
import "./environments.kscript" as environments
import "kscript/client" as client
import "kscript/release" as release

let plan = environments.rollout("stage")
let result = client.get(release.endpoint(plan), timeout: 1s, maxBytes: 1024)
echo release.assess(plan, release.Stage.deploy, result, attempt: 1)
```

Save the probe as `main.kscript`, run `kscript lock main.kscript --env ci` and use `kscript run main.kscript --service /absolute/path/to/kscript-services --env ci --locked`. The endpoint uses the site's published loopback port and its configured health path, defaulting to `/health`. Return HTTP 200 and exactly the expected build marker in the UTF-8 body, including any whitespace. A stale build, redirect, transfer failure or other status fails the check.

A trusted runner owns the delay and one-based attempt counter for each stage. The default is three attempts and the supported range is 1–10. Use `release.rejected(stage)` after a failed apply or `release.assess` after each probe. Handle the returned [Action](src/types.kscript) explicitly.

| Action | Runner responsibility |
| --- | --- |
| `retry` | Wait and probe the same stage with the next attempt number. |
| `promoted` | Record the candidate as active. |
| `rollback` | Review the failed switch, apply the approved rollback and restart the checks with `release.Stage.rollback`. |
| `restored` | Record that the previous build is healthy. |
| `failed` | Stop and escalate the failed recovery. |

The library makes no network calls and never applies a recovery action on its own. Run `python3 -B tests/delivery.py /path/to/kscript /path/to/kscript-services` from the repository root with Rust on PATH. This exercises the granted command with a disposable executable and probes a loopback HTTP server on the locked VM and standalone build.

## Verifying a rollout

A `release.Health` value supports `health->confirms(build)`. It requires `release.healthyStatus` and the exact expected marker. A missing status, another successful status or the wrong build does not promote a rollout.
