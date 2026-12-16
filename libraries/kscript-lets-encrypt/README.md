# Let's Encrypt deployment plans

Plan HTTP-01 issuance and renewal through a reviewed Certbot image. Set `agreeTerms` only if you accept the selected certificate authority's terms. The example uses a placeholder digest and runs without host permissions.

```kscript
import "kscript/lets-encrypt" as environment

let target = environment {
    name: "staging", image: "registry.example.org/team/certbot@sha256:" + "a"->repeat(64),
    domains: ["site.example.org"], email: "ops@example.org", staging: true,
    webroot: "site-challenges", agreeTerms: true
}
assert(environment.deploy("staging", target).program == "docker")
```

Install `kscript/lets-encrypt` and use a reviewed, locally available image by digest. Copy the import and the bare `environment { ... }` block to `environments/staging.kscript`. Omit `let target =` and the assertion. Use `kscript deploy --list`, `kscript deploy --lock` and `kscript deploy --env staging --plan` to review the command and JSON for Docker Compose. The package never invokes Docker itself.

## Issuance and renewal

Create a dedicated, empty Docker volume for `webroot`. The Certbot container writes HTTP-01 challenge files there. Give your HTTP server read-only access and serve `/.well-known/acme-challenge/` from this root on port 80 for every domain. The [nginx provider](../kscript-nginx/README.md) accepts the same `webroot`. Use one to 32 unique lowercase DNS names, a contact email and explicit agreement to the CA terms. Wildcards and custom ACME servers are unsupported.

The plan runs Certbot with a fixed Let's Encrypt directory, a persistent account and a certificate named for the first domain. The example uses staging. Production is the default. Staging and production store credentials on separate project volumes. Treat both as private.

With `scheduled: true` (default), the image needs `certbot`, `/bin/sh`, `touch`, `test`, `rm` and `sleep`. The worker checks immediately on startup and then every `every` seconds (default 86400, range 3600–604800). Certbot decides when a matching certificate needs renewal. A failed check clears the readiness marker and retries at the next interval. Review the container logs after failures. Use `scheduled: false` to run a single check and return Certbot's exit status.

`environment.settings(target)` returns the certificate volume name, challenge volume name and the paths to `fullchain.pem` and `privkey.pem`. Give only the TLS service read access to the certificate volume at `/etc/letsencrypt`. The live files link to the archive in that volume. Configure the TLS service's reload behavior separately.

Use a dedicated project name and a trusted Compose installation. The planner validates the lowercase registry, repository and SHA-256 digest. It never pulls or verifies the image. Names use lowercase ASCII letters, digits and interior hyphens, up to 63 characters. External volume and network names may also use underscores and dots. Check access to each named resource before granting execution.

Run `python3 -B libraries/kscript-backups/tests/plans.py /path/to/kscript` from the repository root to check all four add-ons offline. Add `--compose /path/to/docker-compose` for local configuration validation.
