# kscript/auth

Register accounts and resolve opaque bearer tokens to users. The [public types](src/types.kscript) use KScript's native `email` boundary. User IDs and session expiry come from the provider.

Declare both `kscript/auth` and `kscript/service` in the application. Add `"service": true` alongside the auth dependency's path. Configure `"identity"` with an absolute path to a new private SQLite file in `kscript-services.json` beside the trusted executable. Run the locked app with `--service /absolute/path/to/kscript-services`. Keep the provider, configuration and all database files outside the application's file grants. The provider creates mode 0600 databases on Unix. Identity, jobs and application SQL each require a distinct database.

```kscript
import "kscript/auth" as auth

fn signIn(address: email, password: string): auth.Session? {
    return auth.login(address, password, ttlSeconds: 1800)
}

fn signedIn(token: string): bool {
    return auth.user(token) != null
}
```

- `register(address, password)` returns a user or null for a duplicate or invalid registration. Addresses match without ASCII case distinctions. Registration accepts at least 15 Unicode characters and at most 1024 UTF-8 bytes. It uses the [Argon2id profile](../kscript-crypto/README.md) internally without granting general crypto access.
- `login(address, password)` returns null for invalid credentials. A successful login issues a new independent session. The default lifetime is 3600 seconds, with a range of 1 to 2592000 seconds. `expiresAt` is a Unix timestamp in milliseconds.
- `user(token)` returns the current user or null. The service checks expiration on every lookup. `logout(token)` revokes that session and returns true only when it was active. The database stores a SHA-256 digest of each random 256-bit token. Failed service operations stop execution.

Passwords and tokens are ordinary KScript strings. Keep them out of logs, source, debug sessions and URLs. Use TLS and apply rate limits. For browser cookies set Secure, HttpOnly and an appropriate SameSite policy, and protect writes against CSRF. Verify email ownership and check application permissions separately. See [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) and the [locked integration test](../../tests/identity.kscript).

Use the stable `User.subject` for resource ownership across stores. The provider generates a random 256-bit value for each registration. The numeric `id` is local to a single identity database. Back up and restore the stores together. A replacement identity database cannot recover links to the old subjects.
