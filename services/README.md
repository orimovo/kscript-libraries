# KScript services

One optional executable provides access to resources selected by the operator. KScript applications use typed packages. Programs that do not call a service need neither the binary nor a service process.

## What runs where

A script imports the library for the feature it uses. For example, the [notebook](../examples/notebook/main.kscript) imports `kscript/auth` to verify the signed-in account. The [service package](../libraries/kscript-service/README.md) passes the request to a local process. The [provider](src/main.rs) checks its configuration before opening the identity store.

```mermaid
flowchart LR
  App["KScript app"] --> Auth["kscript/auth"]
  App --> Client["kscript/client"]
  Auth --> Bridge["kscript/service"]
  Client --> Bridge
  Bridge -->|private pipe per worker| Provider["kscript-services"]
  Provider -->|identity| Store["Account store"]
  Provider -->|origins| API["Approved HTTP API"]
```

The process has no public listener. It adds a pipe round trip and a process per active worker using services. A static page, an HTTP listener or ordinary file access with `kscript/io` can run without it. [Mail](../libraries/kscript-mail/README.md) and [chat](../libraries/kscript-ai/README.md) use the outbound client. [Queues](../libraries/kscript-queue/README.md) persist jobs. The application supplies a worker to perform them.

**The provider configuration is shared by the application and all its service-enabled libraries.** A service delegation alone cannot isolate one library to queue operations and another to SQL. Use a separate provider configuration and application for each trust boundary.

## Install a provider

Choose the matching `kscript-services-{linux,macos,windows}-{x64,arm64}` asset from the [catalogue release](https://github.com/orimovo/kscript-libraries/releases). Windows executables end in `.exe`. Verify the file against the release checksum and use the [pinned verifier](../registry/README.md) for signed catalogues. Store it in a private, administrator-controlled directory. On Unix grant the owner execute permission. Keep configuration, executable and databases outside script write grants. On Windows restrict their ACLs to the service account and administrators.

Create `kscript-services.json` alongside that executable. Use a private directory, mode 0700 on Unix, and a regular file, mode 0600. Keep the database files private and separate. Start with an empty JSON object and add only what this app needs. A notebook configuration might contain these paths.

```json
{
  "database": "/srv/notebook/data/notes.sqlite",
  "identity": "/srv/notebook/data/accounts.sqlite",
  "crypto": true
}
```

| Property | Authority |
| --- | --- |
| `database` | [SQL](../libraries/kscript-sql/README.md) and [typed models](../libraries/kscript-orm/README.md) for a private SQLite file or PostgreSQL role |
| `databaseCa` | Certificate authority for [PostgreSQL over TLS](../libraries/kscript-sql/README.md), required for any host other than loopback |
| `identity` | [Accounts and sessions](../libraries/kscript-auth/README.md) in their own SQLite file |
| `authThrottle` | Optional [password attempt limits](#limit-password-attempts) shared by all workers using the same `identity` database |
| `recoveryOutbox` | Optional private directory for [one-time password recovery messages](../examples/browser-auth/README.md). Requires `identity`. Grant access to the trusted sender only and keep the directory outside application file grants. |
| `oidc` | [Sign-in with an OpenID Connect provider](#sign-in-with-openid-connect). Requires `identity` |
| `jobs` | [Persistent job queue](../libraries/kscript-queue/README.md) in its own SQLite file |
| `origins` | Array of exact [HTTP client origins](../libraries/kscript-client/README.md) |
| `crypto` | Set to true for [password hashing, random tokens and HMAC-SHA256](../libraries/kscript-crypto/README.md) |
| `desktop` | Explicit local [Linux display](../libraries/kscript-desktop/README.md) for short, public dialogs |

The service rejects unknown configuration fields, disabled operations and nonempty untagged SQLite databases. Protect PostgreSQL with a dedicated least-privilege role.

## Sign in with OpenID Connect

Starting with `kscript-services` 0.1.0-rc.9, the provider can act as a relying party. It runs the authorization code flow with PKCE (S256), `client_secret_basic` and ES256 ID tokens. The client secret, the tokens and the session digests stay in the provider.

```json
{
  "identity": "/srv/site/data/accounts.sqlite",
  "oidc": {
    "issuer": "https://account.example.org",
    "clientId": "site",
    "clientSecret": "replace with the registered secret",
    "redirectUri": "https://site.example.org/auth/callback",
    "postLogoutRedirectUri": "https://site.example.org/"
  }
}
```

| Property | Rule |
| --- | --- |
| `issuer` | `https`, or `http` on a loopback address for development. No trailing slash. Discovery must name the same issuer |
| `scopes` | Defaults to `["profile", "email"]`. `openid` is always sent |
| `sessionSeconds` | 60 to 2592000, default 2592000 |
| `browserOrigins` | Extra origins allowed for the authorization and logout pages. Token and key requests never leave the issuer's origin |

- Sessions live in the identity database. Only digests of session and login secrets are stored.
- Signed back-channel messages need a `jti` and are accepted once. An account deletion also ends that account's sessions.
- Each provider request has a 1.5-second limit, follows no redirect and reads at most 64 KiB.
- Starting a sign-in needs no credentials. Rate limit the login route. At most 16384 sign-ins can be pending.

## Limit password attempts

Starting with `kscript-services` 0.1.0-rc.5, the identity provider allows five attempts per address in a rolling 60-second window by default. Existing identity databases gain the attempt table on open. This migration preserves accounts, sessions and recovery codes. Upgrade every worker using the database together and give them the same settings.

To override the defaults, supply both integers in the private provider configuration. The example shows the defaults.

```json
{
  "identity": "/srv/notebook/data/accounts.sqlite",
  "authThrottle": { "maxAttempts": 5, "windowSeconds": 60 }
}
```

`maxAttempts` accepts 1 through 100 and `windowSeconds` accepts 1 through 3600. The provider rejects out-of-range values, unknown options and a throttle without an identity store.

- Browser and bearer logins and current-password checks share one allowance per address, ignoring ASCII case. Unknown addresses have the same limits. Each worker reserves an attempt before password hashing. Failed and interrupted attempts expire individually. Further rejections do not extend the wait.
- A rejected login gives the usual invalid-credentials result, even with the right password. Existing sessions and [password recovery](../libraries/kscript-auth/README.md#recovery-delivery) remain usable. Successful login clears verification attempts up to that login. Changing or resetting the password clears the address's verification history and revokes its sessions.
- Registration has a separate allowance with the same settings. Throttled registrations create no account and have the same result as duplicates. The browser helper returns true for either case. The bearer registration helper returns null.

The database holds up to 16,384 reservations, keyed by a digest of the operation and folded address. Protect these digests as sensitive data. Each new attempt removes up to 128 expired rows. At capacity, new checks and registrations fail closed until space becomes available. Public services should also limit traffic by client and in aggregate at the trusted proxy. The provider cannot identify the originating client. An attacker can spend another person's allowance, and a flood of distinct addresses can fill the shared limit.

## Check HTTPS behaviour

The [client](src/client.rs) permits outbound connections to configured origins. Use HTTPS for external services. An origin includes the scheme, hostname and port, and applies to all paths there. The provider disables automatic redirects, retries and proxy discovery. A certificate failure ends the request. Do not retry with HTTP. The only permitted cleartext origins are explicitly allowed numeric loopback addresses.

Run the [certificate checks](../tests/client_tls.rs) from the repository root with Python 3 and OpenSSL available to the test runner.

```sh
cargo test --locked --release --manifest-path services/Cargo.toml -- --ignored --exact client::tls::https_certificate_validation
```

The [loopback fixture](../tests/client_tls.py) uses temporary keys. The provider first refuses an unknown authority. Only the test client trusts the generated authority for the positive control and checks for wrong names, expired certificates and certificates that are not yet valid. The provider does not enforce revocation. Keep its bundled roots up to date. For public inbound HTTPS, terminate TLS at a trusted reverse proxy and keep the application listener private.

## Invoke the provider

Install `kscript/service@rc` and the packages you need from the matching preview catalogue. Select each trusted wrapper explicitly with `"service": true` in the application's dependency record. Run `kscript lib get` after reviewing the manifest. The [notebook](../examples/notebook/README.md) shows the full setup.

```sh
kscript lock main.kscript
kscript tree main.kscript --why kscript/auth --locked
kscript run main.kscript --service /srv/notebook/bin/kscript-services-linux-x64 --locked
```

Each active worker reuses a private subprocess and its database connections. The process receives no command arguments, environment credentials or service path from the script. The runtime passes UTF-8 fields over bounded pipes. A failed exchange retires that connection without replay. Never assume that a timed-out operation rolled back. Use idempotency keys and check persisted state before retrying writes. Monitor the combined memory of the app and its workers, including password hashing, database caches and native dialogs.
