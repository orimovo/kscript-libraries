# Caddy deployment plans

Validate domains and generate a Caddyfile and a Compose plan for an existing application. The example uses a placeholder digest and runs without host permissions.

```kscript
import "kscript/caddy" as environment

let target = environment {
    name: "staging", image: "registry.example.org/team/caddy@sha256:" + "a"->repeat(64),
    domains: ["site.example.org"], email: "ops@example.org", staging: true, upstream: "worker"
}
assert(environment.deploy("staging", target).program == "docker")
```

Install `kscript/caddy` and use a reviewed, locally available image by digest. Copy the import and the bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the assertion. Use `kscript deploy --list`, `kscript deploy --lock` and `kscript deploy --env staging --plan` to review the command and JSON for Docker Compose. The package never invokes Docker itself.

## Site and storage

- Supply one to 32 unique lowercase DNS names in `domains`. Use `localhost` for a local certificate. Set `email` for ACME notices. The example uses the staging CA. Set `staging: false` for production and use a separate deployment name to isolate the certificate store.
- Caddy publishes TCP ports 80 and 443 by default. Use `public: false` behind a front end. Route the domains and challenge requests to Caddy before requesting certificates. The container keeps `/data` and `/config` on project volumes. Protect them as private key material.
- `environment.config(target)` renders the Caddyfile. The plan mounts it through Compose inline configs at `/etc/caddy/Caddyfile`. Use a Caddy 2 image with the standard startup command. The health check runs `caddy adapt`, which checks configuration syntax. Verify certificate issuance and backend reachability separately.
- `upstream` defaults to `app`, `appPort` to 8080 and `service` to `caddy`. If the backend belongs to another Compose project, set `networks` to a list of pre-existing networks such as `["shop_default"]`. Ensure the backend resolves on one of them. `memory` sets the limit in MiB, default 128.
- `serve: {downloads: "site-files"}` exposes a read-only named volume with directory listings at `/downloads/`. Use a single path segment per entry. Only mount trusted, public assets without symlinks to private files.
- For a custom Caddyfile, bake it into the reviewed image and set `useImageConfig: true`. The image owns the sites and upstream. Leave `email`, `staging`, `upstream` and `appPort` at their defaults. `domains` still records the intended sites for validation. The planner cannot inspect image contents.

Use a dedicated project name and a trusted Compose installation. The planner validates the lowercase registry, repository and SHA-256 digest. It never pulls or verifies the image. Names use lowercase ASCII letters, digits and interior hyphens, up to 63 characters. External volume and network names may also use underscores and dots. Check access to each named resource before granting execution.

Run `python3 -B libraries/kscript-backups/tests/plans.py /path/to/kscript` from the repository root to check all four add-ons offline. Add `--compose /path/to/docker-compose` for local configuration validation.
