# kscript/auth

Register accounts and resolve opaque bearer tokens to users. The [public types](src/types.kscript) use KScript's native `email` boundary. User IDs and session expiry come from the provider.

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

## Application responsibilities

Passwords and tokens are ordinary KScript strings. Keep them out of logs, source, debug sessions and URLs. Use TLS and apply rate limits. For browser cookies set Secure, HttpOnly and an appropriate SameSite policy, and protect writes against CSRF. Verify email ownership and check application permissions separately. See [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) and the [locked integration test](../../tests/identity.kscript).

Use the stable `User.subject` for resource ownership across stores. The provider generates a random 256-bit value for each registration. The numeric `id` is local to a single identity database. Back up and restore the stores together. A replacement identity database cannot recover links to the old subjects.
