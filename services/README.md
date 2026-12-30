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

The process has no public listener. It adds a pipe round trip and a process per active worker using services. A static page, an HTTP listener or ordinary file access with `kscript/io` can run without it. [Mail](../libraries/kscript-mail/README.md) has mailers of its own, and [ai](../libraries/kscript-ai/README.md) has models. Neither uses `origins`. [Queues](../libraries/kscript-queue/README.md) persist jobs. The application supplies a worker to perform them.

**The provider configuration is shared by the application and all its service-enabled libraries.** A service delegation alone cannot isolate one library to queue operations and another to SQL. Use a separate provider configuration and application for each trust boundary.

## Install a provider

Choose the matching `kscript-services-{linux,macos,windows}-{x64,arm64}` asset from the [catalogue release](https://github.com/orimovo/kscript-libraries/releases). Windows executables end in `.exe`. Verify the file against the release checksum and use the [pinned verifier](../registry/README.md) for signed catalogues. Store it in a private, administrator-controlled directory. On Unix grant the owner execute permission. Keep configuration, executable and databases outside script write grants. On Windows restrict their ACLs to the service account and administrators. `new-key` does that for the key it writes, and the service says at start when others can read a key of `oidcProvider`.

Create `kscript-services.json` alongside that executable. Use a private directory, mode 0700 on Unix, and a regular file, mode 0600. Keep the database files private and separate. Start with an empty JSON object and add only what this app needs. From 0.1.0-rc.53 a program is told `settings_missing` when the file is not there, and on Unix `settings_open` when others can open it. `kscript-services check` says `configuration` or `permissions` for the same. A server that runs picks the file up once it is there and closed to others: the one request that finds it fails, and the next is served. A notebook configuration might contain these paths.

```json
{
  "database": "/srv/notebook/data/notes.sqlite",
  "identity": "/srv/notebook/data/accounts.sqlite",
  "crypto": true
}
```

| Property | Authority |
| --- | --- |
| `database` | [SQL](../libraries/kscript-sql/README.md) and [typed models](../libraries/kscript-orm/README.md) for a private SQLite file or PostgreSQL role. [MySQL and MariaDB](../libraries/kscript-sql/README.md#mysql-and-mariadb) take statements, migrations, `kscript db` and typed models |
| `databaseCa` | Certificate authority for [PostgreSQL over TLS](../libraries/kscript-sql/README.md), required for any host other than loopback, or a `privateNetwork` |
| `logDatabaseErrors` | Set to true to write [what the database said](#see-what-the-database-said) to a file. Off by default. ⚠️ Rows and values can appear in it |
| `databasePasswordFile`, `identityPasswordFile`, `jobsPasswordFile`, `redisPasswordFile` | The [file with the password](#a-password-in-a-file) of that address. In `shared` it is `passwordFile` |
| `identity` | [Accounts and sessions](../libraries/kscript-auth/README.md) in their own SQLite file, or in [PostgreSQL](#keep-accounts-in-postgresql) |
| `authThrottle` | Optional [password attempt limits](#limit-password-attempts) shared by all workers using the same `identity` database |
| `recoveryOutbox` | Optional private directory for [one-time password recovery messages](../examples/browser-auth/README.md). Requires `identity`. Grant access to the trusted sender only and keep the directory outside application file grants. |
| `mail` | [Mail servers, senders and limits](#send-mail). Without it no mail leaves the machine |
| `ai` | [Models, keys and limits](#ask-a-model). Without it only a test has answers |
| `accountMail` | [Links by mail](#mail-links-to-people) to sign in, confirm or change an address, and reset a password. Requires `recoveryOutbox` |
| `state` | File for what the provider keeps itself, such as mail for a worker and questions to a model. Default: `kscript-services-state.sqlite` beside the executable, made on first use |
| `visits` | File for what [`kscript/session`](../libraries/kscript-session/README.md) keeps for visitors. Default: `kscript-services-visits.sqlite` beside the executable, made on the first value |
| `codes` | How long each mailed code works, in seconds |
| `passwordMinimum` | A [shorter password minimum](#a-shorter-password-minimum), 8 to 15. Requires `identity` |
| `passkeys` | [Sign-in with a passkey](#passkeys). Requires `identity` |
| `sessions` | `{"seconds": 86400, "idleSeconds": 7200}`: the longest a sign-in lasts, and the longest it may stay quiet, whatever the program asks for. It only shortens: sessions that are open stay as they are. `idleSeconds` is for browser sessions, not the tokens of `auth.login`. Requires `identity` |
| `tokens` | The [longest life of a named token](#limit-how-long-tokens-last). Requires `identity` |
| `accounts` | [Powers over every account](#give-an-application-powers-over-accounts) for one application. Requires `identity` |
| `oidc` | [Sign-in with an OpenID Connect provider](#sign-in-with-openid-connect). Requires `identity` |
| `jobs` | [Persistent job queue](../libraries/kscript-queue/README.md) in its own SQLite file, in [PostgreSQL](#where-jobs-are-kept) or in [Redis](#redis-or-valkey) |
| `jobsCa`, `jobsName` | Certificate authority for that server, and a name to keep several queues apart in one database |
| `shared` | [Cache, locks and limits](#share-state-between-workers) shared by all workers, in its own SQLite file, in PostgreSQL or in Redis |
| `redis` | [Values, counters and lists](../libraries/kscript-redis/README.md) in Redis or Valkey. With `"scripts": true` also [scripts of your own](../libraries/kscript-redis/README.md#scripts-of-your-own), which reach every key. Then every script the program or any package with a service grant sends runs, also one built at run time |
| `databases`, `redisNamed`, `jobsNamed` | [Further connections by name](#further-connections) |
| `privateNetwork` | Set to true to allow Redis, PostgreSQL, MySQL and MariaDB without TLS on private addresses as well as this machine, such as on a container network. From 0.1.0-rc.46 a name in `origins` or a bucket’s `origin` may also be asked over plain HTTP, when it resolves to such addresses only. ⚠️ Anybody on that network can read what is sent. To ask a server that these rules refuse, the application, not this file, names the bucket or the exact origin in [`allowPlainHttp`](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#optional-service-processes) of its `kscript.json`. It takes a KScript release later than 0.18.0 |
| `origins` | Array of exact [HTTP client origins](../libraries/kscript-client/README.md) |
| `anyPublicOrigin` | Set to true to let `kscript/client` call [any public HTTPS address](#call-any-public-address). Off by default |
| `proxy` | [Proxy](#send-requests-through-a-proxy) of `kscript/client`, with `proxyAuthFile` or `proxyAuthEnv` for its sign-in |
| `crypto` | Set to true for [password hashing, random tokens, HMAC-SHA256 and Ed25519](../libraries/kscript-crypto/README.md) |
| `desktop` | Explicit local [Linux display](../libraries/kscript-desktop/README.md) for short, public dialogs |

The service rejects unknown configuration fields, disabled operations and SQLite files with tables that it did not make, until [`kscript db adopt`](../libraries/kscript-database/README.md#start-with-a-database-that-has-tables) takes one over. Protect PostgreSQL with a dedicated least-privilege role.

## Further connections

A program reaches them by name only. Every address stands here, never in a program. A further database also has to be [listed by the application](../libraries/kscript-sql/README.md#another-database).

```json
{
  "database": "/srv/shop/data/shop.sqlite",
  "databases": { "reports": "postgresql://app@127.0.0.1:5432/reports" },
  "redisNamed": { "stats": "redis://127.0.0.1:6379/1" },
  "jobsNamed": { "slow": "/srv/shop/data/slow.sqlite" }
}
```

| Rule | |
| --- | --- |
| Names | Small letters, digits, `_` and `-`, at most 64. At most 16 of each kind |
| A password | In the address. The file is readable by its owner only |
| TLS | The certificate authorities of the system. `databaseCa` and `jobsCa` are for the main ones |
| Refused at the start | A file written as in another setting. A PostgreSQL database with the host, port, user and database name of another one. ⚠️ Another spelling of the same file or host is not noticed |
| ⚠️ A server that is down | Every PostgreSQL database and job store is connected when the first request arrives, after at most 10 seconds for one that never answers. One that cannot be reached stops the whole service from starting, and one that hangs a connection later ends it. Redis servers are connected at first use. From 0.1.0-rc.38 the start log of a site does not wait for them |
| A name that is not here | The call fails, and nothing goes to the main connection |
| ⚠️ Transactions | `->atomic()` and `parallel` do not work on a named database. Both are refused |

## An address from a variable

A platform hands an address over in a variable, such as `DATABASE_URL`. The settings name it, and `passVariables` lets it reach the service. Nothing is picked up by itself.

```json
{
  "database": { "variable": "DATABASE_URL" },
  "redis": { "variable": "REDIS_URL" },
  "jobs": { "variable": "REDIS_URL" },
  "shared": { "url": { "variable": "REDIS_URL" } },
  "passVariables": ["DATABASE_URL", "REDIS_URL"]
}
```

| Setting | The variable holds |
| --- | --- |
| `database`, `databases` | `postgresql://`, `postgres://`, `mysql://` or `mariadb://` |
| `identity` | `postgresql://` or `postgres://` |
| `redis`, `redisNamed`, `identitySessions` | `redis://`, `rediss://`, `valkey://` or `valkeys://` |
| `jobs`, `jobsNamed`, `shared.url` | One of PostgreSQL or Redis |

The value follows the rules of a written address: TLS, `privateNetwork`, password files, and no two settings on one database. A variable that `passVariables` does not list, that is missing or that holds anything else, such as a file path, stops the service. `redis` can have `ca`, `name` and `scripts` beside `variable`. Needs a compiler that [passes variables](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#variables-that-a-provider-gets). Test: [the address rules](src/address.rs).

## A password in a file

Docker, Kubernetes and `kscript/server` give a program its password as a file. Leave it out of the address and name the file.

```json
{
  "database": "postgresql://app@database:5432/shop",
  "databasePasswordFile": "/run/secrets/DATABASE_PASSWORD",
  "privateNetwork": true
}
```

| Rule | |
| --- | --- |
| The file | One line of at most 4,096 bytes, read at each start. One line end is removed |
| Who may read it | Anybody that its folder lets in. Only the owner may change it |
| Refused | A password in the address too, an empty or missing file, a link out of its folder. The error names the setting and never the content |

## See what the database said

A program gets a code such as `sql_error`, never the database's own text. To read that text, set `"logDatabaseErrors": true`. It needs `kscript-services` 0.1.0-rc.36.

⚠️ Rows and values can appear in the log, such as the one that broke a unique rule. Protect it as you protect the database, and turn it off again when you have what you need.

| Rule | |
| --- | --- |
| Where | `kscript-services-database.log` beside the executable, mode 0600. Keep it outside script grants |
| What | One line for a request or a sign-in that failed: seconds since 1970, the operation or `open`, and the driver's text. Not the statement and not the password of the connection |
| Which | `database` only, not `databases`, jobs or shared state |
| Size | At 1 MiB the file starts again |
| Refused | A file that others can open, or a link, stops the provider at the start |

## Sign in with OpenID Connect

Starting with `kscript-services` 0.1.0-rc.11, the provider can act as a relying party. It runs the authorization code flow with PKCE (S256), `client_secret_basic` and ES256 ID tokens. The client secret, the tokens and the session digests stay in the provider.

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
| `signInSeconds` | How long a person has to finish a sign-in at the provider, 60 to 3600, default 600. From 0.1.0-rc.41. Update all workers together before raising it, so that no account deletion is missed |
| `browserOrigins` | Extra origins allowed for the authorization and logout pages. Token and key requests never leave the issuer's origin |
| `claims` | Up to 16 further claims of the ID token that the application may read, such as `["picture", "groups"]`. Not `email`. From 0.1.0-rc.37 |
| `accounts` | `true` lets a sign-in end in [the session of an account](../libraries/kscript-oidc/README.md#one-sign-in-with-kscriptauth): it can then make accounts, for verified addresses. Off by default. From 0.1.0-rc.47. Update all workers first |

- Starting with `kscript-services` 0.1.0-rc.13, `oidc.begin` takes `prompt` (`login` or empty) and `maxAge` (0 to 2592000 or empty). They are stored with the pending sign-in, sent as `prompt` and `max_age`, and make the callback require a sound `auth_time`. `finish` returns it as an eighth value, empty when absent. Pending sign-ins from an older store gain the two columns on open. See the [step-up rules](../libraries/kscript-oidc/README.md#step-up-sign-in). Tests: `cargo test --locked --manifest-path services/Cargo.toml oidc` and `python3 -B tests/oidc.py KSCRIPT SERVICE`.
- Sessions live in the identity database. Only digests of session and login secrets are stored.
- Signed back-channel messages need a `jti` and are accepted once. An account deletion also ends that account's sessions, and a sign-in of the same subject is refused for 61 minutes after it.
- Each provider request has a 1.2-second limit, follows no redirect and reads at most 64 KiB.
- Starting a sign-in needs no credentials. Rate limit the login route, for example with [kscript/shared](../libraries/kscript-shared/README.md). At most 16384 sign-ins are pending. A newer one then drops the oldest.
- After a failed discovery or key request, the provider waits 10 seconds before trying again.
- Applications sharing an identity database keep separate sessions by `clientId`.
- Key your own records on the account `subject`. The email address is only for display.

⚠️ Update to 0.1.0-rc.37 on all workers that share the identity file at the same time, and do not go back. The update adds a column to the sign-in sessions, so an older service fails to sign anyone in with the file. A claim that `parseJson` cannot read, such as a number above 9223372036854775807 or more than 32 levels of lists, is left out.

## A shorter password minimum

A new password has at least 15 characters. A project can lower that for itself, never below 8:

```json
"passwordMinimum": 10
```

| What | How it works |
| --- | --- |
| Range | 8 to 15. Another value stops the service at the start with `configuration` |
| Log | The service says the value when it starts. A site of a KScript after 0.17.0 also prints it in its start log, as `Service  passwordMinimum is 10. The default is 15.` |
| Covers | Registration, password changes and resets, and accounts that you import |
| Your form | A rule of its own, such as `hidden string with { min: 15, max: 1024 }`, still applies: change it too |

⚠️ A shorter password is easier to guess. Keep [the attempt limits](#limit-password-attempts) on, and show `auth.passwordStrength(password, minimum: 10)`. It needs `kscript-services` 0.1.0-rc.37.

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

### Sign-ins while imported hashes are held

While [imported password hashes](../libraries/kscript-auth/README.md#accounts-of-another-system) remain in the identity file, only a few password checks run at once, so that sign-ins leave a worker free for other requests. A further one is refused at once, and `kscript/auth` answers it with `429` and `Retry-After: 1`. Nothing is checked or counted for it. So it is also for a caller that waited three seconds for the database to ask for its turn.

A worker runs one check at a time, so the limit is one fewer than the workers that serve, and no more than the processor cores, as checks that share a core can take longer than a request has. It is at least 1. The host tells the provider the number of workers in `KSCRIPT_SERVE_WORKERS`.

The cores are those the provider process may use when it starts. On Linux an affinity mask and a CPU quota count, such as the CPU limit of a container, rounded down to whole cores. Elsewhere a limit on the process may not be seen.

| `--workers` | Checks at once |
| --- | --- |
| 1 | 1. ⚠️ The limit does not help: there is no other worker to leave free |
| 2 | 1 |
| 3 to 32 | The lower of one fewer than the workers and the cores, such as 2 for 8 workers on 2 cores |
| Not known | 1. So it is with a KScript that does not set the variable, and with a value that is not a number from 1 to 32 |

Servers that share an identity file share the count of running checks, and each holds to the limit of its own workers.

Every refused sign-in takes the same work: one check of our own kind of hash and one of each imported kind that is held.

⚠️ Import as few kinds as you can. Each one makes every refused sign-in slower, and many costly kinds can stop sign-ins.

The memory for password checks grows with the limit: each check of an imported hash may use up to 64 MiB.

Slowest page while 40 sign-ins ran at once beside 10 page loads, on one machine with a release build, not repeated on others. Measured before every refusal took the same work:

| Workers | No limit | 1 check at once | 2 checks at once |
| --- | --- | --- | --- |
| 2 | 2.0 s | instant | 1.5 s |
| 4 | 1.0 s | instant | instant |

2 checks on 2 workers refuse nothing, which is why two workers get 1. More than 2 checks at once were not measured.

## Limit how long tokens last

People make [named tokens](../libraries/kscript-auth/README.md#tokens-for-programs) that last until somebody revokes them. To give each new one an end, add `tokens` to the provider's configuration:

```json
{
  "identity": "/srv/notebook/data/accounts.sqlite",
  "tokens": { "maxSeconds": 7776000 }
}
```

`maxSeconds` takes 1 to 315360000 (ten years). A longer or missing time becomes this one. Tokens from before the change keep their end.

## Send mail

From 0.1.0-rc.22 the provider sends the mail of [kscript/mail](../libraries/kscript-mail/README.md). A program can name a mailer. It never sees a server, a password or a key.

```json
{
  "mail": {
    "default": "shop",
    "from": { "email": "shop@books.example", "name": "Books" },
    "mailers": {
      "shop": { "transport": "smtp", "host": "smtp.books.example", "user": "shop", "passwordFile": "/srv/books/private/smtp.key" },
      "bulk": { "transport": "sendgrid", "keyFile": "/srv/books/private/sendgrid.key" }
    },
    "errors": { "to": ["ops@books.example"] }
  }
}
```

For a local inbox such as Mailpit:

```json
{
  "mail": {
    "default": "inbox",
    "from": { "email": "shop@books.example" },
    "mailers": { "inbox": { "transport": "smtp", "host": "127.0.0.1", "encryption": "none" } }
  }
}
```

| `mail` | Rule |
| --- | --- |
| `default` | A mailer, `log` (the program prints the mail) or `fake` (kept for a test). Default `log`. With `log` or `fake` no mail leaves the machine, also when a program names a mailer |
| `from` | The usual sender, `email` and optional `name` |
| `allowFrom` | Other senders that a program may use: addresses, or `@books.example` for a whole domain. Real mail needs `from` or `allowFrom` |
| `maxPerMinute` | For all workers together, 1 to 100,000. Default 60. After a quiet minute this many can go at once, and then one by one at that speed |
| `keepDays`, `keepBytes` | How long and how much mail waits for a worker. Default 7 days (1 to 30) and 256 MiB |
| `errors` | `to` gets the [failures](../libraries/kscript-mail/README.md#failures-by-mail), at most one mail every `everySeconds` (300). Needs `from` |

| A mailer with `smtp` | Rule |
| --- | --- |
| `encryption` | `starttls` (default, port 587), `tls` (port 465) or `none` (port 1025) |
| `host`, `port` | One server. Its certificate must have this name |
| `user`, and `password`, `passwordFile` or `passwordEnv` | Optional sign-in. A file is read for each mail, so a new password needs no restart |
| `ca` | A private file with the only authorities to trust for this server. For a server with a certificate of your own |
| `plain` | ⚠️ `true` allows `none` to a server that is not a numeric address of this machine, such as `localhost` or a container. Everybody on the way can read mail and password |

A mailer with `sendgrid` takes `key`, `keyFile` or `keyEnv`, and `origin` for another service with the same interface.

- A file with a key is regular, not a link, has mode 0600 and at most 16 KiB. Otherwise the provider does not start.
- ⚠️ `passwordEnv` and `keyEnv` do not work yet with `kscript --service`. The host gives the provider no variables.
- A server that stops offering STARTTLS gets no mail. A certificate is always checked.
- The state file holds mail in plain form until it was sent. Use a private directory. All workers of one machine share it.

## Ask a model

From 0.1.0-rc.22 the provider asks the models of [kscript/ai](../libraries/kscript-ai/README.md). A program names an entry, such as `using: "fast"`. It never sees a server or a key.

```json
{
  "ai": {
    "default": "claude",
    "models": {
      "claude": { "adapter": "claude", "keyFile": "/srv/books/private/claude.key" },
      "fast": { "adapter": "claude", "keyFile": "/srv/books/private/claude.key", "model": "claude-haiku-5-5" }
    }
  }
}
```

On your own machine, with the sign-in of the [ant command](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart) after `ant auth login`, or with a local model:

```json
{
  "ai": {
    "default": "dev",
    "models": {
      "dev": { "adapter": "claude", "ant": "/usr/local/bin/ant" },
      "local": { "adapter": "ollama", "model": "llama3.2", "context": 32768 }
    }
  }
}
```

| `ai` | Rule |
| --- | --- |
| `default` | The entry for a program that names none, or `fake`: then every answer comes from `ai.fake`, also for a program that names an entry |
| `maxPerMinute` | Questions and rounds of tool calls for all workers together, 1 to 100,000. Default 60. After a quiet minute this many can go at once. Another try of the same question does not count |

| An entry of `models` | Rule |
| --- | --- |
| `adapter` | `claude`, `completions` (servers with `/v1/chat/completions`), `ollama` or `fake` |
| `key`, `keyFile` or `keyEnv` | One of them for `claude`, optional for the others. A file is read for each question, so a new key needs no restart |
| `ant` | Only for `claude`, in place of a key: the absolute path of the program itself, not of a link. Nobody else may be able to write to it. Asked again after 5 minutes or when the server refuses the token |
| `origin` or `originEnv` | `https://…`, or `http://` with a numeric address of this machine. `completions` needs it |
| `path` | Only for `completions`, when it is not `/v1/chat/completions` |
| `model` or `modelEnv` | `claude` uses `claude-opus-5-6` without it. The others need it |
| `models` | Other models that a program may name |
| `maxTokens` | The longest answer that a program may ask for, up to 128,000. Default 16,000 |
| `retries` | The most tries after the first that a program may ask for, 0 to 5. Default 5 |
| `fallbacks` | Only for `claude`: whether the server may let another model answer what a safety check of the first one stopped. Default: yes for the models that have this |
| `context` | Only for `ollama`: the size of its memory in tokens. ⚠️ Ollama cuts a longer question without a word |

- ⚠️ `keyEnv`, `originEnv` and `modelEnv` do not work yet with `kscript --service`. The host gives the provider no variables.
- ⚠️ `claude-opus-5-6` needs an account that keeps data for 30 days. With no retention use `"model": "claude-opus-5-5"`.
- The state file holds a question until it is answered and the answer for a day, at most 256 MiB, in plain form. The next question removes what is older. Use a private directory.
- The key, and the token of `ant`, are taken out of the errors of a server before a program hears them.

## Buckets

From 0.1.0-rc.33 the provider signs requests to an S3-compatible server for [kscript/bucket](../libraries/kscript-bucket/README.md). The program names an entry of `buckets` and never sees its key.

```json
{"buckets": {"files": {"origin": "http://127.0.0.1:9000", "bucket": "shop-files",
  "keyId": "shop", "secretFile": "/etc/shop/s3-secret"}}}
```

| Setting | Meaning |
| --- | --- |
| `origin` | HTTPS, or plain HTTP to a numeric address of this machine, or to a name on a `privateNetwork`. It does not need to be in `origins` |
| `bucket` | The one bucket of this entry |
| `region` | Default `us-east-1`. `auto` for Cloudflare R2 |
| `keyId` | The access key id |
| `secret`, `secretFile` or `secretEnv` | One of them. ⚠️ `secretEnv` does not work with `kscript --service`, which gives the provider no variables |

- A program reaches only the named buckets, with the signature of AWS version 4. Redirects are not followed.
- Every package with `"service": true` can use every bucket in it, and can make links to their files that last up to 7 days. Give an application its own key with no more rights than it needs.
- Tests: [bucket.py](../tests/bucket.py), and the published AWS example signatures in [sign.rs](src/bucket/sign.rs).

## Mail links to people

From 0.1.0-rc.18 the provider writes and sends the messages of [kscript/auth](../libraries/kscript-auth/README.md#links-by-mail). An application cannot choose the link, the sender or the text.

```json
{
  "identity": "/srv/notebook/data/accounts.sqlite",
  "recoveryOutbox": "/srv/notebook/private/outbox",
  "accountMail": {
    "site": "https://notebook.example",
    "from": "accounts@notebook.example",
    "mailer": "accounts"
  },
  "mail": {
    "default": "accounts",
    "from": { "email": "accounts@notebook.example" },
    "mailers": { "accounts": { "transport": "sendgrid", "keyFile": "/srv/notebook/private/sendgrid.key" } }
  }
}
```

| Property | Rule |
| --- | --- |
| `site` | The public HTTPS origin of the application, with no trailing slash. Without `mailer` it can be `http://localhost:8000`, `http://127.0.0.1:8000` or `http://[::1]:8000`, with any port, to develop on one computer |
| `from` | The sender's address |
| `paths` | The page of each link: `reset`, `signIn`, `verify`, `address`, `recover`, `stopRecovery`. Defaults: `/reset-password`, `/sign-in`, `/verify-address`, `/change-address`, `/recover-account`, `/stop-recovery` |
| `texts` | Your own words: `reset`, `signIn`, `verify`, `address`, `notice`, each with `subject` and `text`. `{site}`, `{minutes}` and `{link}` are filled in. `{link}` must be in each text except `notice` |
| `texts` for [passkeys](#passkeys) | `recover` with `{link}`, `{stop}` and `{hours}`, `passkeyHint` with `{link}`, and the notices `passkeyAdded`, `passkeyRemoved` and `passkeyRecovered` |
| `mailer` | One of the [mailers](#send-mail). Without it, or while `mail.default` is `log` or `fake`, the finished messages stay in the outbox for a sender of your own |

`"codes": {"reset": 900, "signIn": 900, "verify": 3600, "address": 3600}` shows the default times. Each takes 300 to 3600 seconds.

- A thread of the provider sends, so an answer never waits for the mail server. Several workers share an outbox, and a rename decides who sends a message.
- A refused message is tried again every 30 seconds until its code ends. `ks-mail-error.json` in the outbox then holds the last code, the status of the server and the time, and no address. The next message that goes out removes it.
- A crash between the answer of the mail server and the clean-up can send a message twice.
- At start, and every ten minutes that somebody asks for a link, the provider removes what a crash left: messages that have ended and unfinished ones. It leaves other files alone.
- If a code cannot be stored, for example on a full disk, a guest still gets the usual answer and no mail goes out. An error would show who has an account.

| File in the outbox | Holds |
| --- | --- |
| `ks-{reset,sign-in,verify,address}-<digest of the code>.json` | `kind`, `address`, `code`, `expiresAt`, and with `accountMail` also `link`, `from`, `subject`, `text` |
| `ks-{recover-account,passkey-hint}-….json` | The links for a lost passkey, with `code` and `stop`, or a hint without a code |
| `ks-passkey-{added,removed,recovered}-….json` | A notice, without a code |
| `ks-notice-<digest>.json` | The notice to the old address. No code |
| `ks-….<seconds>.claim` | A message that is being sent, or waits for its next try |

## Passkeys

From 0.1.0-rc.26, for the [passkeys of kscript/auth](../libraries/kscript-auth/README.md#passkeys). With `accountMail`, `"passkeys": {}` is enough. Without `passkeys` every operation for them is denied.

```json
{
  "identity": "/srv/notebook/data/accounts.sqlite",
  "passkeys": { "site": "https://notebook.example", "name": "Notebook" }
}
```

| Property | Rule |
| --- | --- |
| `site` | The public HTTPS origin of the application, the same as `http.origin` in its `kscript.json`. Default: the site of `accountMail`. Two different ones are refused. `http://localhost` is for one computer, with any port, and never with a mail service |
| `name` | What the device shows. Default: the host of the site |
| `domain` | A parent of the host, such as `notebook.example` for `https://app.notebook.example`. ⚠️ Every site under it can ask for these passkeys, and a change of it makes all of them useless. Never a name such as `com`, which is refused, or `co.uk`, which the provider takes and every browser refuses |
| `recoveryHours` | How long the link for a lost passkey waits, 1 to 168. Default 24. The address gets a mail at the start, and its owner has this long to say no |

| Case | What the provider does |
| --- | --- |
| Checks | The origin, the site, one challenge of its own that is five minutes old at most and used once, the signature, and that the person unlocked the device |
| Keys | ES256 and RS256. It stores the public key, a counter and a name. No picture of a finger or face, and no private key, ever leaves the device |
| A counter that goes back | It refuses the answer, because somebody may have copied the key |
| The make of a device | It asks for no certificate and does not look at one |
| Accounts without a password | With a confirmed address, closed to every mailed code. Only the [slow way back](../libraries/kscript-auth/README.md#a-lost-passkey) opens them |
| The same with an unconfirmed address | The first mailed link or reset opens it, removes every passkey, session, token and waiting code, and confirms the address |

⚠️ Do not go back to an older provider once accounts have passkeys. It does not know them, so a mailed link would open an account that has only passkeys. Update all workers together. Tests: `cargo test --locked --manifest-path services/Cargo.toml passkeys` and `python3 -B tests/passkeys.py KSCRIPT SERVICE`.

## Give an application powers over accounts

From 0.1.0-rc.18 one application can read all accounts, open sessions, manage and import accounts, through [`auth.accounts(key)`](../libraries/kscript-auth/README.md#reach-every-account). All of it is off by default.

```sh
umask 077
openssl rand -hex 32 > accounts.key
tr -d '\n' < accounts.key | openssl dgst -sha256
```

Put the digest in the provider's configuration. Leave out every power that the application does not need.

```json
{
  "identity": "/srv/notebook/data/accounts.sqlite",
  "accounts": {
    "keyDigest": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "allow": ["read", "signIn"],
    "fields": ["email", "name"]
  }
}
```

| Power | Allows |
| --- | --- |
| `read` | Find, count and list accounts, and list the deleted ones. Never a hash, session or code |
| `signIn` | Open a browser session for any account, without its password |
| `manage` | Create, change and delete accounts, set passwords, end sessions, list and end named tokens |
| `import` | Bring in accounts with an Argon2id hash |

`fields` names what the application sees of an account: `email`, `name`, `facts`, `createdAt`, `updatedAt` and `verifiedAt`, and `passkeys` for the names and times of its passkeys (from 0.1.0-rc.47). The number and the subject are always given. **Left out, it names none.** From 0.1.0-rc.42; before that a key saw every field. Without `email`, `findAddress` is refused.

`fields` limits what the key reads. It does not limit what `signIn` or `manage` can do: an application with either can act as a person, and a signed-in person sees their whole account. Give those powers only to an application that may see everything. A key with `manage` or `import` can also learn whether an address has an account, because making a second one answers `duplicate`.

Update all workers before you rely on `deleted`: an older one deletes without recording it.

⚠️ Keep `accounts.key` in a private folder, mode 0600, and give the application that folder with `--read`. An imported package can send frames to the provider, but it cannot read the file. To replace the key, change the digest and restart.

## Keep accounts in PostgreSQL

From 0.1.0-rc.45 `identity` can be a PostgreSQL address, so that several servers have the same accounts, sessions, tokens and passkeys. No program changes.

```json
{
  "identity": "postgresql://shop_accounts@db.example.org/shop",
  "identityPasswordFile": "/srv/shop/secrets/accounts.password",
  "identityCa": "/srv/shop/certs/db.pem"
}
```

| Setting | Meaning |
| --- | --- |
| `identityPasswordFile` | The [file with the password](#a-password-in-a-file) |
| `identityCa` | The certificate authority of the server. Required for any host other than loopback, or a `privateNetwork` |
| `identityName` | Keeps the accounts of several sites apart in one database, up to 32 letters, digits and `-`. The schema is `kscript_identity` or `kscript_identity_NAME` |

On the first open the provider makes that schema and its tables, and the `citext` extension if the database has none, so that an address is found in any letter case. The role needs the right to create them, or somebody makes them first. Give it a role of its own: the provider refuses the address of `database`, and application SQL must have no rights on the schema.

| Case | What to expect |
| --- | --- |
| Accounts in a file | Not moved. The server starts empty. [Import](#give-an-application-powers-over-accounts) the accounts with their hashes. Sessions and tokens do not come along |
| Writes | One at a time across all servers, as in a file. A write that waits 3 seconds for its turn fails |
| Clocks | Sessions and codes end by the clock of the database. A guest's form and a passkey challenge end by the clock of the server that made them, so keep the servers' clocks in step |
| Mail | Each server has its own `recoveryOutbox` and sends what it wrote |
| A deleted account | Its rows are gone, but PostgreSQL keeps old bytes in its files and journal until its own cleanup, and in backups |
| A NUL character | A session value or name with one is refused. A file keeps it |
| Guests' stored values of [`kscript/session`](../libraries/kscript-session/README.md) | Stay in `visits`, a file of each server |

Tests: `KSCRIPT_TEST_IDENTITY=postgresql://… cargo test --locked --manifest-path services/Cargo.toml identity` runs the identity tests on a disposable database, and the same with `oidc`.

## Keep sessions in Redis

From 0.1.0-rc.47 browser sessions, the values kept in them and the sessions of `auth.login` can live in Redis or Valkey, while accounts stay in `identity`, a file or PostgreSQL. Named tokens, codes, passkeys and OpenID Connect sessions stay in `identity`.

```json
{
  "identity": "postgresql://shop_accounts@db.example.org/shop",
  "identitySessions": "rediss://shop_sessions@redis.example.org:6380",
  "identitySessionsPasswordFile": "/srv/shop/secrets/sessions.password"
}
```

| Setting | Meaning |
| --- | --- |
| `identitySessions` | The [address](../libraries/kscript-redis/README.md#address) of the server, with the [rules](#redis-or-valkey) of a queue there: TLS, version and no eviction of every key |
| `identitySessionsCa`, `identitySessionsPasswordFile` | Its certificate authority and the [file with the password](#a-password-in-a-file) |
| `identityName` | Also keeps the sessions of several sites apart on one server. Give each site its own: without one they share the room for 65,536 guests with values |

Each use of a session still reads its account from `identity`. So a new password, a deleted account and [`accounts->signOut`](../libraries/kscript-auth/README.md#reach-every-account) end every session even when Redis cannot be reached then. `browserLogout(..., everywhere: true)` needs the session that asks, so it fails while Redis is down, as every use of a session does. A server that restarts without its data signs everybody out. After a failover a session that was signed out on its own can come back until it ends.

⚠️ Turning it on signs browsers and `auth.login` out: the sessions in the store are deleted. Update every server before you turn it on: an older one that changes a password does not end the sessions in Redis. Everything is below `{kscript_sessions}:`, which `kscript/redis` cannot open. Give it a user of its own, as in [rights on a server](#rights-on-a-redis-server). A script of the application reaches every key of its user, so with `"redis": {"scripts": true}` the provider refuses the same server.

Tests: `KSCRIPT_TEST_SESSIONS=redis python3 -B tests/redis_server.py cargo test --locked --manifest-path services/Cargo.toml identity`.

## Upgrade an identity file

| From | What happens on open |
| --- | --- |
| Before 0.1.0-rc.18 | New columns and tables. Accounts, passwords, sessions, bearer tokens and reset codes stay. Old accounts have no `createdAt` and count as not confirmed. A guest's form session stays too, and new ones have no row |
| Back to 0.1.0-rc.16 | It opens the upgraded file. Guests start again, and named tokens and session values are not used. ⚠️ A password change there does not end the named tokens, which work again after the next update. It does not know quiet limits, so such a session lives until its fixed end |

Update all workers together. An older one refuses the guests of a newer one.

| Case | What the provider does |
| --- | --- |
| A deleted account | Its name, address, facts, values and hash are removed from the file and its journal. If another worker is busy, the journal follows with a later write. Its subject and the time of the deletion are kept with no end, for `deleted`. Backups keep what they had |
| A clock that is set back | Codes, quiet sessions and recent sign-ins from the time ahead do not count. Failed attempts from then lock nobody out. Fixed ends of sessions and tokens move with the clock |

The file also holds the key that proves a guest's form session. Keep the file as private as before. With a copy of the key somebody can pretend to be a new guest, and no more than that.

Update the provider before `kscript/auth` 0.1.0-rc.10. The new library throws with an older provider. An older library works with the new provider. Tests: `cargo test --locked --manifest-path services/Cargo.toml accounts_tests` opens [a file that 0.1.0-rc.16 made](../tests/fixtures/identity/make.py), and `python3 -B tests/accounts.py KSCRIPT SERVICE` and `python3 -B tests/sessions.py KSCRIPT SERVICE` run the [accounts](../examples/accounts/README.md) and [basket](../examples/basket/README.md) examples.

## Reads marked by the host

A frame may start with the field `read` (from 0.1.0-rc.15). The mark asks the provider to refuse writes. It is not trusted and grants nothing. A KScript after 0.19.0 refuses a program that writes it.

| Marked operation | Check |
| --- | --- |
| `sql.query` | One SELECT. PostgreSQL runs it in a `READ ONLY` transaction that is always rolled back. SQLite runs it only if the prepared statement is read-only, with a fixed function list |
| `sql.on`, a name, `sql.query` | The same, on that [further database](#further-connections). No other operation behind `sql.on` |
| `http.request` or `http.requestBytes` with `GET` or `HEAD` | The usual origin, header and size checks. A method override header such as `X-HTTP-Method-Override` is `read_only` |
| Anything else, including a second mark | `read_only`, before any store or connection is used |

An unmarked `sql.query` runs with the same protection. ⚠️ A `READ ONLY` transaction does not stop PostgreSQL administration functions or extensions with their own connections ([limits](../libraries/kscript-sql/README.md#bound-values-and-migrations)). Use a least-privilege role. Tests: [service_reads.rs](../tests/service_reads.rs) and [service_reads.py](../tests/service_reads.py).

## Transactions that stay open

From 0.1.0-rc.20. Only the host writes the mark `held`, for the functions of `kscript/sql` that [`atomic`](../libraries/kscript-sql/README.md#read-decide-and-write-as-one-change) uses, so it always knows that something is open.

| Frame | Reply |
| --- | --- |
| `held`, `sql.begin`, milliseconds (1 to 30000) | The depth. Inside another one it is a savepoint, up to 8. Without the mark: `host_version` |
| `sql.commit`, depth | The depth that is left |
| `sql.undo`, depth | The depth that is left, why it ended by itself, and the operation that was refused |
| `done` | Rolls back what is open. The host sends it when a run or a request ends |

While one is open, everything but `sql.*`, `crypto.*` and `http.jsonString` is refused with `transaction_open`, migrations too. It ends by itself at its time limit and when the pipe closes. Tests: [atomic.py](../tests/atomic.py).

## Migrations

From 0.1.0-rc.20. A plan is the version, the up statements and the down statements of each migration, as for `sql.migrate`.

| Operation | Does |
| --- | --- |
| `sql.status`, plan | Dialect, `local` or `remote`, `new`, `same` or `changed`, the number of tables, and for each version that ran its place in the plan, or 0 |
| `sql.change`, action, dry, from, take, losses, plan | `up`, `down`, `fresh` or `baseline` in one transaction, for up to 15 minutes. A loss is a version and a SELECT: when it finds a row, nothing is saved. `from` is the version the losses are for: `down` needs exactly this one and `up` at least. PostgreSQL ends it within a second after this process is gone |
| `sql.adopt`, ending | Copies a SQLite file that another program made and marks it. It checks the file first |
| `sql.describe` | Each table, column, index and reference of a SQLite file |

On SQLite, a run that makes a table again or drops one looks at every foreign key once at the end (`sql_reference`), not at each statement. `REBUILD note,age` stands before the statements of such a copy and names the columns it leaves out. A column that is missing and not named stops it (`sql_column`), and the other indexes are made again.

SQLite does not read `"note"` as a text when there is no such column, except in a migration. A text with the character `\u0000` is refused (`sql_bind`). Tests: [tests_change.rs](src/storage/tests_change.rs) and [database_command.py](../tests/database_command.py).

## Answers that take long

From 0.1.0-rc.23 a request can go on after the frame that started it, up to 15 minutes. Any provider process with the same state file can read the answer.

| Frame | Reply |
| --- | --- |
| `http.start` and the fields of `http.requestBytes` | `running` and a random id |
| `http.wait`, id, milliseconds up to 4,000 | `running`, or the answer as `http.requestBytes` has it |

| Limit | Value |
| --- | --- |
| At once | 8 for each provider, then `busy` |
| Kept | An hour, or a minute after it was read. Then `gone` |
| All answers | 64 MiB. The oldest one that is done goes first, otherwise `full` |
| Ended while it waited | `lost`, and never sent again |

⚠️ The state file holds the answers as plain text until they go. It never holds a request, its headers or its address. Tests: [client_later.rs](../tests/client_later.rs) and [client_waits.py](../tests/client_waits.py).

## Bytes and large answers

From 0.1.0-rc.20 a frame may end with bytes, and an answer may come in parts.

| Frame | Reply |
| --- | --- |
| `features` | Also lists `bytes` and `stream` |
| Fields, then one last field whose length has bit 31 set | That field is bytes and not text. Only `http.requestBytes` takes one |
| `http.requestBytes`, method, URL, milliseconds, `maxBytes`, an empty field, headers … | Status, an empty field, headers …, and the body as bytes |
| `stream`, id, milliseconds, `http.download`, URL, `maxBytes`, headers … | Status, an empty field, headers …, and the first part of a 2xx answer |
| `next`, id | The next part of up to 256 KiB, or no bytes: that was all |
| `http.add`, then bytes | From 0.1.0-rc.33: a piece of a body, up to 64 MiB together. `http.drop` forgets them |
| `http.startHeld`, method, URL, milliseconds, `maxBytes`, an empty field, headers … | As `http.start`, with the pieces as the body |
| `http.pause`, milliseconds | Waits, at most 60 s. For a next try |
| `cancel`, id | Drops the download and closes its connection |

| Limit | Value |
| --- | --- |
| Frame of text only | 1 MiB, as before |
| Frame that ends in bytes | 1,114,112 bytes, of which 1 MiB are the bytes |
| One download | 4 GiB and 15 minutes, one at a time per process |
| Silence of the other server | 5 seconds, then `timeout` |

An answer that ends before its `Content-Length` is `network`. The host keeps the parts in a file of its own and gives it a name only after the last one. Tests: [service_bytes.rs](../tests/service_bytes.rs) and [client_files.py](../tests/client_files.py).

## Stop a read

From 0.1.0-rc.16 the host can stop a marked read and keep this process. Every frame gets exactly one reply, in order.

| Frame | Reply |
| --- | --- |
| `features` | `within`, and more in later versions. An older provider answers with an error, so a host can tell |
| `within`, id, milliseconds, `read`, operation … | The reply of the read, or `cancelled`. Without the mark: `read_only`. The time is capped at 5 seconds |
| `cancel`, id | Empty if it stopped the running read with that id, else `not_running`. A malformed one is `input` |

| Store | What a cancel or the deadline does |
| --- | --- |
| PostgreSQL | The time left is the `statement_timeout` of each statement of the read, so the server ends the query even if this process is gone. A cancel sends a CancelRequest until the query ends, then drops the session. The next request connects again |
| SQLite | Interrupts the query. Waiting for a writer ends within about 20 ms |
| HTTP | Drops the request and closes its connection. ⚠️ The origin may still finish what it started |

- A host with no other request on the pipe can only stop its own read. Ids are not shared between workers.
- A cancelled read is never sent again. A write cannot be cancelled.
- When the pipe closes or breaks, the running read is cancelled.
- A script can send these frames through `hostService`. They grant nothing and cannot put the pipe out of step.
- The database address stays in memory to connect again. One connection is attempted at a time. If one hangs for 10 seconds the process ends, as at startup.

Tests: [service_cancel.rs](../tests/service_cancel.rs).

## Where jobs are kept

| `jobs` | For | Notes |
| --- | --- | --- |
| An absolute path | One server | A SQLite file of its own |
| `postgresql://user:password@host/database` | Several servers, from 0.1.0-rc.17 | Any host but loopback needs TLS, as for [`database`](../libraries/kscript-sql/README.md) |
| `rediss://user:password@host:6380`, or `valkeys://` | Several servers, from 0.1.0-rc.21 | [Redis 6.2 or newer, or Valkey](#redis-or-valkey) |

```json
{
  "jobs": "postgresql://shop_jobs:replace-me@db.example.org/shop",
  "jobsCa": "/srv/shop/ca.pem",
  "jobsName": "shop"
}
```

| PostgreSQL | Rule |
| --- | --- |
| Tables | In a schema of their own, `kscript_jobs`, or `kscript_jobs_shop` with a `jobsName` (letters, digits and single hyphens, up to 32). Never in `public`. Tables that somebody else made there are left alone |
| Role | Give it a role of its own. It may create its schema at the first start, or `CREATE SCHEMA kscript_jobs_shop AUTHORIZATION shop_jobs` does it before. `database` with the same user, server and database is refused, as application SQL could then read the jobs |
| Address and password | Stay in this file. No program, reply, error or log contains them |
| Encoding | The database must be UTF-8 |
| Server unreachable or slow | The call fails with `unavailable`, and the next one connects again. A write whose outcome is unknown is never sent twice |

Every store keeps the same promises. [One set of tests](src/jobs/tests.rs) checks them on each.

| About | Promise |
| --- | --- |
| Delivery | At least once. Two workers never hold one job, unless the lease of the first ran out |
| Time | The store's clock decides about delays, leases and schedules. Servers need no common clock |
| Order | The job that is due first, then the lower ID. IDs rise and are never used again |
| Keys | One outstanding job for each queue and key, failed ones included |
| Stop | Once `stop` has returned, no worker or scheduler gets another job until `resume` |
| Schedules | One server queues a tick, however many ask |

| Start says | Meaning |
| --- | --- |
| `configuration` | A malformed address, a missing `jobsCa` for PostgreSQL, a bad `jobsName`, or a role that is also the one of `database` |
| `store_schema` | The role may not create or use its schema or tables |
| `store_format` | A newer version changed the tables in a way this one cannot work with |
| `storage` | Not UTF-8, or tables that are no job store |
| `unavailable` | No connection |

| Versions | Rule |
| --- | --- |
| Upgrade | The first new program adds what is missing. Older ones go on with the same store, so upgrade one server after the other |
| An older provider with new libraries | Counting, listing and clearing waiting jobs and calendar times need 0.1.0-rc.17. Listing failed jobs, running them again and removing them needs 0.1.0-rc.27 for a queue with a dead-letter queue. They fail with an error whose `needs` says so. A worker may still take one job of a batch just after `stop`. All else works |
| ⚠️ Text | From 0.1.0-rc.17 a payload or key with the character U+0000 is refused with `input`, in every store, as PostgreSQL cannot hold it |

There is no tool to move jobs from one store to another. Let the workers finish the old store first.

## Redis or Valkey

A queue, shared state and [kscript/redis](../libraries/kscript-redis/README.md) can each have a server. The addresses have [one form](../libraries/kscript-redis/README.md#address).

```json
{
  "jobs": "rediss://shop:replace-me@redis.example.org:6380",
  "jobsName": "shop",
  "shared": {"url": "rediss://shop:replace-me@redis.example.org:6380", "name": "shop"},
  "redis": "rediss://pages:replace-me@redis.example.org:6380/1"
}
```

```sh
./kscript-services check
```

This connects to each of them and says what to change. The service itself connects at the first call, and again after a lost connection, so a program goes on when the server is back. `jobsCa` and `ca` are only for a certificate of your own authority.

| About | Rule |
| --- | --- |
| Version | Redis 6.2 or newer, or Valkey, without cluster mode. A hosted cluster works when its endpoint hides it |
| Failover | Use one name that follows the primary. Sentinel is not asked |
| Memory | `maxmemory-policy noeviction` for jobs and shared state. An `allkeys-…` policy is refused, as the server could drop jobs and locks |
| No memory left | New jobs and values are refused with `store_full`. Workers still take, retry and finish jobs, which makes room |
| Persistence | `appendonly yes`, or a restart empties the queue |
| Keys | Everything is below `{kscript_jobs}:` and `{kscript_shared}:`, or `{kscript_jobs_shop}:` with a name. kscript/redis cannot open these |
| Pauses | One operation removes at most 1,000 jobs or values at a time, so others wait for a few milliseconds at most |

⚠️ **Redis answers before a job is safe on disk.** PostgreSQL answers after. So a queue in Redis keeps its promises only while the server keeps its data:

| When | What can happen |
| --- | --- |
| The server crashes with `appendonly yes` | The last second is lost: a new job is missing, or a finished one runs again. With `appendfsync always` nothing is lost, and each write is slower |
| It restarts without persistence | All jobs, locks and counts are gone |
| It fails over to a replica that was behind | As in a crash, and a lock can be held twice, or a limit counts too low |
| The reply to `dispatch` is lost | Unknown whether the job was added. Dispatch again with the same `key:` and there is only one |

If no job may be lost, use PostgreSQL or `appendfsync always`.

### Rights on a Redis server

Give each address a user of its own with these rights and no more.

```text
ACL SETUSER shop  on >replace-me ~{kscript_* +@read +@write -@dangerous +evalsha +eval +time +info +ping +select
ACL SETUSER pages on >replace-me ~page:* +get +mget +set +del +exists +pexpire +pttl +incrby +rpush +lpop +lrange +ping +select
```

The first is for `jobs` and `shared`, the second for `redis` with keys that begin with `page:`. The [tests](../tests/redis_server.py) run with the same rights.

| `check` or a call says | Change |
| --- | --- |
| `unavailable` | The server does not run, or the host or port is wrong. Some servers also just hang up or stay silent when only one side uses TLS |
| `login` | User or password |
| `permission` | The rights above |
| `tls` | `rediss://` for a server with TLS and `redis://` for one without, a certificate that fits the name, or `ca` |
| `cluster`, `database` | A server without cluster mode, or a database that is there |
| `store_eviction` | `maxmemory-policy noeviction` |
| `store_full` | The server has no memory left |
| `store_version`, `store_format` | A newer server, or a newer `kscript-services` |
| `store_info` | The right `+info` |

## Share state between workers

Each connection gets a fresh VM, so [kscript/shared](../libraries/kscript-shared/README.md) keeps cross-request state here. Name one place, `path` or `url`. The example shows the defaults of the rest.

```json
{
  "shared": { "path": "/srv/app/data/shared.sqlite", "maxEntries": 65536, "maxBytes": 67108864, "maxKeys": 65536 }
}
```

`maxEntries` and `maxKeys` accept 1 through 1,048,576 and `maxBytes` 1 through 1 GiB.

| Place | For | Notes |
| --- | --- | --- |
| `"path": "/srv/app/data/shared.sqlite"` | One server | A SQLite file of its own |
| `"url": "postgresql://user:password@host/database"` | Several servers, from 0.1.0-rc.17 | The rules of a [queue in PostgreSQL](#where-jobs-are-kept): `ca` for any host but loopback, `name` to keep several apart, a role that is not the one of `database`, and a schema of its own, `kscript_shared` or `kscript_shared_shop` |
| `"url": "rediss://user:password@host:6380"` | Several servers, from 0.1.0-rc.21 | [Redis or Valkey](#redis-or-valkey), with `ca` and `name` as above |

The same program runs with either. Workers and servers that name the same place share state, which survives restarts. Give all of them the same three limits.

- The cache holds at most `maxEntries` values and `maxBytes` of value data. Expired values go first, then those closest to expiry. A value is at most 1,000,000 bytes. One write evicts a bounded number of values, 8,192 in a file and 8,000 in Redis: a large value that needs more is refused, keeps the space it freed and succeeds on a later try.
- Stored values are cache data and can be evicted at any time. Keep records that must survive in a database. `put` and `forget` ignore locks, so only writers that use `save` are fenced.
- Locks and limit counters each hold at most `maxKeys` keys. A full table refuses new locks and hits, and a new limit key stays refused until a window ends, up to its `per`. Live leases and counts are never evicted.
- `lock` answers busy, which `shared.lock` gives as `null`, while somebody holds the lock or the table is full. In a file, a free lock waits up to a second for other writes, also when its `wait` is shorter, and then fails as an error.
- A lease lasts at most a day and one call waits at most 2 seconds. `kscript/shared` asks again for up to an hour. Waiting polls without holding a database lock and is not first come, first served. `shared.free` ends a lease by its key, so any library with the grant can end any lock. Before 0.1.0-rc.34 a lease lasts at most 60 seconds, and there is no `free` or `timeLeft`.
- Keys and lease tokens are stored as SHA-256 digests. Key digests are unsalted, so addresses and other guessable keys can be recovered. Protect the store. **Values are stored as plain text.** Keep secrets out.
- ⚠️ A value written with a `group` is the exception: its key and group are stored as they are, so that [`keys(group)`](../libraries/kscript-shared/README.md#list-keys) can list them. They count toward `maxBytes` and go with the value. An ended one is listed no more, and leaves the store with its value at a later write.
- Expiry follows the clock of the host, or of the PostgreSQL or Redis server. Stepping it back keeps leases, values and windows alive longer. Stepping it forward ends them early.
- Every service-enabled library in the application can read and change every key. Key prefixes are not a boundary.
- Recent writes to a file can be lost on power failure. The request deadline still applies: a timed-out call may already have counted or taken a lease.
- Anyone who can create many distinct keys can fill a table. Prefer keys for signed-in users and limit clients at the proxy too.

## Call any public address

`"anyPublicOrigin": true` lets the application and every library that may use the service call any public HTTPS address, listed or not. ⚠️ Any of them can then send what it holds anywhere on the internet. Leave it off when you can name the origins. No program or package can turn it on. It needs `kscript-services` 0.1.0-rc.36.

| Rule for an unlisted origin | |
| --- | --- |
| Scheme | HTTPS only |
| Address | Public. This machine and the addresses of its interfaces, private and local networks, the addresses of cloud platforms for their own data and special blocks are refused with `denied` |
| Names | Looked up before the connection, which then uses the checked addresses. One refused address refuses the name |
| Redirects | Never followed by the provider. [`follow`](../libraries/kscript-client/README.md#redirects-and-cookies) asks again, so every address is checked |

⚠️ Listed `origins` keep their own rules, private ones too. A URL that comes from a user can name one of them, directly or through a redirect that `follow` takes. Check such a URL in the program before you ask for it.

List a private API in `origins`. The check knows address ranges and the interfaces of this machine, not your network: a public address that leads back to either passes. On a machine with `ip_nonlocal_bind` every unlisted origin is refused. In an IPv6-only network with DNS64, a name with only IPv4 is refused. It cannot be used with `proxy`, which looks names up itself.

## Send requests through a proxy

```json
{ "origins": ["https://api.example.org"], "proxy": "http://proxy.corp:3128", "proxyAuthFile": "/run/secrets/PROXY_AUTH" }
```

| Rule | |
| --- | --- |
| Who | `kscript/client` only, from `kscript-services` 0.1.0-rc.36. Mail, models, sign-in and buckets connect directly |
| What | HTTPS through a `CONNECT` tunnel, so TLS stays end to end and `origins` are checked as before. Plain HTTP to this machine, `localhost`, `127.0.0.1` and `::1` go directly |
| Address | `http://host:port`, with no name, password or path |
| Sign-in | `proxyAuthFile` or `proxyAuthEnv` holds `name:password`. A file is read when the connection is set up |

⚠️ The sign-in reaches an `http://` proxy unencrypted.

⚠️ `proxyAuthEnv` does not work yet with `kscript --service`, as for other variables.

## Check HTTPS behaviour

The [client](src/client.rs) permits outbound connections to configured origins, unless [`anyPublicOrigin`](#call-any-public-address) is on. Use HTTPS for external services. An origin includes the scheme, hostname and port, and applies to all paths there. The provider disables automatic redirects, retries and proxy discovery. It uses a [proxy](#send-requests-through-a-proxy) only when the settings name one. A certificate failure ends the request. Do not retry with HTTP. The only permitted cleartext origins are explicitly allowed numeric loopback addresses.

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

Each active worker reuses a private subprocess and its database connections. The process receives no command arguments, environment credentials or service path from the script. The runtime passes fields over bounded pipes. A failed exchange retires that connection without replay. Never assume that a timed-out operation rolled back. Use idempotency keys and check persisted state before retrying writes. Monitor the combined memory of the app and its workers, including password hashing, database caches and native dialogs.

## Ed25519 in `crypto`

Starting with `kscript-services` 0.1.0-rc.12, the `crypto` service signs, verifies and generates Ed25519 keys (`crypto.signEd25519`, `crypto.verifyEd25519`, `crypto.ed25519KeyPair`). It uses `ring`. From 0.1.0-rc.14 a small-order public key (all 14 encodings of the eight small-order points) is refused with `input`, and a small-order R in a signature verifies `false`, closing the identity-point forgery. Keys and signatures are standard base64 and messages are UTF-8 text up to 64 KiB. Errors are fixed codes (`input`, `crypto`, `random`) and never carry key, message or signature text. The private seed exists only in the request and the reply. Tests: `cargo test --locked --manifest-path services/Cargo.toml identity` and `python3 -B tests/identity.py KSCRIPT SERVICE`.

## Hashes, sealed values and PEM keys in `crypto`

From 0.1.0-rc.34 the same `"crypto": true` also gives SHA-512, the old SHA-1 and MD5 digests, HMAC with SHA-1 or SHA-512, AES-256-GCM, and ES256 and RS256 with PEM and JWK keys ([package](../libraries/kscript-crypto/README.md)). Encryption and signatures are `ring`'s, MD5 is the `md-5` that the PostgreSQL client brings. The service keeps no key: each request carries its own, and the nonce is made here. Errors are the fixed codes `input`, `crypto` and `random`. A value that does not open is an answer, not an error, and says no more for a wrong key than for a changed text. Tests: `cargo test --locked --manifest-path services/Cargo.toml identity` and `python3 -B tests/crypto.py KSCRIPT SERVICE`.
