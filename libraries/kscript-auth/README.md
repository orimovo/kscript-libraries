# kscript/auth

Register accounts and authenticate with browser cookies or opaque bearer tokens. The [public types](src/types.kscript) use KScript's native `email` boundary. User IDs and session expiry come from the provider.

Use a host-enabled KScript build. Declare both `kscript/auth` and `kscript/service` in the application. Add `"service": true` alongside the auth dependency's path. Configure `"identity"` with an absolute path to a new private SQLite file in `kscript-services.json` beside the trusted executable. Run the locked app with `--service /absolute/path/to/kscript-services`. Keep the provider, configuration and all database files outside the application's file grants. The provider creates mode 0600 databases on Unix. Identity, jobs and application SQL each require a distinct database.

```kscript
import "kscript/auth" as auth

fn signIn(address: email, password: string): auth.Session? {
    return auth.login(address, password, ttlSeconds: 1800)
}

fn canRead(headers: map, storedOwner: string?): bool {
    let authorization: string? = headers->get("authorization", null)
    let identity: auth.Identity = auth.authenticate(authorization)
    return identity->owns(storedOwner)
}
```

- `register(address, password)` returns a user or null for a duplicate or invalid registration. Addresses match without ASCII case distinctions. Registration accepts at least `auth.minimumPasswordLength` (15) Unicode characters and at most 1024 UTF-8 bytes. It uses the [Argon2id profile](../kscript-crypto/README.md) internally without granting general crypto access.
- `login(address, password)` returns null for invalid credentials. A successful login issues a new independent session. The default lifetime is `auth.defaultSessionSeconds` (3600 seconds), with a range of 1 to 2592000 seconds. `expiresAt` is a Unix timestamp in milliseconds.
- `user(token)` returns the current user or null. The service checks expiration on every lookup. `logout(token)` revokes that session and returns true only when it was active. The database stores a SHA-256 digest of each random 256-bit token. Failed service operations stop execution.

## Request guards

Call `auth.authenticate(authorization)` once per request. Pass the value of a single Authorization header, using `null` for an absent header. The [HTTP adapter](../kscript-http/README.md) lowercases field names, trims outer whitespace and rejects duplicates. Check that the request was accepted before inspecting its headers. A rejected request can have an empty header map.

| Header | `identity.state` | `identity.user` | `identity->isSignedIn()` | `identity->isGuest()` |
| --- | --- | --- | --- | --- |
| Absent | `auth.State.guest` | `null` | false | true |
| Valid bearer session | `auth.State.authenticated` | `auth.User` | true | false |
| Empty, malformed, unknown, expired or revoked | `auth.State.invalid` | `null` | false | false |

The parser accepts the case-insensitive scheme `Bearer`, one space and exactly 64 lowercase hexadecimal characters. Use `isGuest()` for guest-only routes. Negating `isSignedIn()` would admit invalid credentials. Guest access gives no persistent guest identifier or ownership.

`identity->owns(storedOwner)` requires a signed-in user and an exact match with the resource's stored subject. Use the authenticated subject to scope queries and writes. Never take the identity or stored owner from a request body. KScript interfaces are structural, so applications must use the value returned by `authenticate` as the source of identity.

`auth.signOut(authorization)` revokes only the presented session and returns false for missing or invalid credentials. End the request after sign-out. An identity contains the user and state only and reflects the time of lookup. Discard it after the request and authenticate again on each subsequent request.

## Browser sessions

The [account example](../../examples/browser-auth/README.md) includes sign-up, login, protected forms, session rotation, sign-out, password changes and recovery. Use the matching HTTP adapter and identity provider. Existing identity databases gain separate browser and recovery tables on open. Existing bearer sessions remain valid until expiry, logout or a password change.

1. Dispatch an accepted `http.Request`. Supply the configured public HTTPS origin, including any nondefault port, in lowercase with no trailing slash. Preserve Host and Origin through a trusted TLS proxy. Never derive this setting from a request.
2. On GET call `auth.browser(request, origin)` once. Check `view.identity->isSignedIn()` or `view.identity->isGuest()`. Reject `State.invalid`. A missing cookie starts a 15-minute anonymous form session. An unknown, expired or revoked session is invalid and returns a clearing cookie. Malformed or duplicate session cookies and mixed Authorization headers are rejected.
3. Pass `view.setCookie` directly to `http.respond(..., setCookie: view.setCookie)` even when clearing a stale cookie. Only `view.csrf` goes in the hidden form field. Never put the complete view, the cookie or the request into rendered HTML or logs.
4. Send `auth.referrerPolicy` (`same-origin`) as the `Referrer-Policy` of every page that holds such a form, and declare it in the root manifest. See [Referrer-Policy](#referrer-policy).
5. On POST use the decoded form body and reject duplicate or unexpected fields. Call one of the helpers below with `request, origin, csrf` followed by the listed arguments. They check the accepted request, Host, exact Origin, same-origin fetch metadata when present, a live cookie and a session-bound CSRF proof. Supply the submitted proof from the form. Do not substitute a fresh server-side value.

| Helper | Additional arguments | Success |
| --- | --- | --- |
| `browserPost` | None | A request-scoped `Identity`. Check sign-in and ownership before application writes. |
| `browserRegister` | `address, password` | True for both new and duplicate registrations. Guest only. |
| `browserLogin` | `address, password, ttlSeconds` | New cookie. Consumes the anonymous session. The lifetime defaults to 3600 seconds. |
| `browserRotate` | None | New signed-in cookie and CSRF proof on the next GET. Preserves the original expiry. |
| `browserLogout` | None | Clearing cookie. Revokes the current signed-in browser session. |
| `changePassword` | `current, password` | Clearing cookie after checking the signed-in user's current password. |
| `requestRecovery` | `address` | Same true result for known, unknown and throttled addresses. Guest only. |
| `resetPassword` | `code, password` | Clearing cookie. Consumes the recovery code and guest session. |

For failed validation, the cookie helpers return null, the boolean helpers return false and `browserPost` returns an invalid identity. Provider denial and protocol errors stop execution. On success send the returned cookie through `http.respond` and end the request. The `__Host-kscript` cookie is Secure, HttpOnly, SameSite=Lax by default and scoped to the host and root path. The provider hashes its random 256-bit value and checks absolute expiry on every use. Browser and bearer credentials are separate. Both password operations revoke every browser and bearer session and outstanding recovery code for the affected user in the password transaction.

### Ready guards

```kscript
import "kscript/auth" as auth
import "kscript/routes" as routes

fn account(): string => "Your account"
fn signIn(): string => "Sign in"

routes {
    get("/account", account)->use(auth.member)
    get("/sign-in", signIn)->use(auth.visitor)
}
```

| Request | `auth.member` | `auth.visitor` |
| --- | --- | --- |
| Signed in, by session cookie or bearer token | Yes | No |
| No cookie and no token | No | Yes |
| Form session of a guest, or a session that ended | No | Yes |
| Cookie and token together, a bad token, a malformed or repeated cookie | No | No |
| No token, and sent from another site by `Sec-Fetch-Site` or `Origin` | No | No |
| A write with a cookie and no `Origin` | No | No |

A refused request answers 403. Pass `failure: http.unauthorized` to `use` for 401.

- The guards need no origin. They compare with `https://` and the `Host` header, so keep that header through a proxy.
- ⚠️ A guard is not a form proof. A handler that changes something for a cookie still calls `browserPost(request, origin, csrf)`.
- For the user in a handler, call `auth.browser(request, origin)`, or ask for `user: auth.User` when only tokens are used.
- `auth.signedIn` and `auth.guest` read bearer tokens only, as before.

### Referrer-Policy

⚠️ Without this, real browsers get 403 on every form. `kscript/http` sends `no-referrer` by default, and a browser then posts `Origin: null`.

| Where | What |
| --- | --- |
| Root `kscript.json` | `"http": {"referrerPolicy": ["same-origin"]}` |
| Each page with a form | `routes.html(body)->withHeader("Referrer-Policy", auth.referrerPolicy)` |

- `same-origin` sends nothing to other sites. Your own site sees the full URL, so keep secrets out of URLs.
- Leave the other pages on the default.
- If the manifest entry is missing, the page does not load: the connection closes without an answer and stderr logs `KS_THROW`. A proxy usually shows that as 502.
- `auth.referrerPolicy` needs `kscript/auth` 0.1.0-rc.9 or later.

### SameSite

The cookie is `Lax` by default. For `Strict`, pass `sameSite: http.SameSite.Strict` to `browser`, `browserLogin` and `browserRotate`, or set it for the whole app in the root manifest. The manifest can only tighten.

```json
{"schemaVersion": 1, "http": {"sessionSameSite": ["Strict"]}}
```

Both need `kscript/http` 0.3.0-rc.3 or later, and the manifest key needs a `kscript` release that accepts it.

Under `Lax` a top-level link from another site carries the cookie. Never change state in a `GET` handler. `browser` still refuses a cross-site `GET`, and every `browser*` POST still checks the origin, `Sec-Fetch-Site` and CSRF token.

### Recovery delivery

Recovery is disabled by default. Configure an absolute `recoveryOutbox` path alongside `identity` in `kscript-services.json`. Use a dedicated private directory outside the project, static files and application grants. The [sender setup](../../examples/browser-auth/README.md#separate-delivery-worker) describes its format, permissions and cleanup. The application cannot select the destination path, override the stored recipient or retrieve a recovery code through the service API.

Each code has 256 random bits, expires in 15 minutes and can be redeemed once. The database holds only its SHA-256 digest. A request within 60 seconds keeps the existing code. After that window a successful replacement invalidates the prior code. A failed outbox write rolls back issuance. An accepted request does not indicate mail delivery. Responses use a common minimum delay to reduce timing differences. Slow storage and contention can still affect latency. Rate-limit public endpoints and monitor outbox processing separately.

## Application responsibilities

Passwords and tokens are ordinary KScript strings. Keep them out of logs, source, debug sessions and URLs. Use TLS and apply rate limits. Verify email ownership and check application permissions separately. See [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) and the [locked integration test](../../tests/identity.test.kscript).

Use the stable `User.subject` for resource ownership across stores. The provider generates a random 256-bit value for each registration. The numeric `id` is local to a single identity database. Back up and restore the stores together. A replacement identity database cannot recover links to the old subjects.
