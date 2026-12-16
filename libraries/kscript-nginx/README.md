# Nginx deployment plans

Generate an nginx server block and a Compose plan for an existing application. The example uses a placeholder digest and runs without host permissions.

```kscript
import "kscript/nginx" as environment

let target = environment {
    name: "staging", image: "registry.example.org/team/nginx@sha256:" + "a"->repeat(64),
    upstream: "worker", serve: {downloads: "site-files"}
}
assert(environment.deploy("staging", target).program == "docker")
```

Install `kscript/nginx` and use a reviewed, locally available image by digest. Copy the import and the bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the assertion. Use `kscript deploy --list`, `kscript deploy --lock` and `kscript deploy --env staging --plan` to review the command and JSON for Docker Compose. The package never invokes Docker itself.

## Routing

Use an unprivileged nginx image with configuration at `/etc/nginx/conf.d/default.conf`, writable state in `/tmp` and `nginx -t` available. Compose mounts the generated server block as an inline config. `environment.config(target)` returns the original nginx text. The plan doubles dollar signs for Compose interpolation.

- The service listens on `port` 8080 by default. Ports 1024–65535 are supported. `public: true` publishes it on host port 80 and sets forwarded client and protocol headers from the connection. The default private mode preserves the upstream proxy's forwarding headers. Admit only trusted proxies on that network.
- `service` defaults to `nginx`, `upstream` to `app` and `appPort` to 8080. To reach another Compose project, join its existing network through `networks: ["shop_default"]` and set the matching upstream service. Docker DNS resolves the upstream on demand. The configuration probe does not confirm that the upstream is ready.
- `serve` maps single path segments to existing, read-only Docker volumes with directory listings. The example exposes `site-files` at `/downloads/`. Supply only trusted public content. Set `webroot` to the shared challenge volume from [Let's Encrypt](../kscript-lets-encrypt/README.md) to serve `/.well-known/acme-challenge/` directly.
- `memory` defaults to 128 MiB and `readOnly` to true. For custom configuration and includes, bake them into the reviewed image, set `useImageConfig: true` and leave `upstream`, `appPort` and `webroot` unset. Match `port` to the image's listener.

Use a dedicated project name and a trusted Compose installation. The planner validates the lowercase registry, repository and SHA-256 digest. It never pulls or verifies the image. Names use lowercase ASCII letters, digits and interior hyphens, up to 63 characters. External volume and network names may also use underscores and dots. Check access to each named resource before granting execution.

Run `python3 -B libraries/kscript-backups/tests/plans.py /path/to/kscript` from the repository root to check all four add-ons offline. Add `--compose /path/to/docker-compose` for local configuration validation.
