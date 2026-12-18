# kscript/oidc

Sign people in with an OpenID Connect provider. The [provider service](../../services/README.md#sign-in-with-openid-connect) holds the client secret, checks tokens and owns sessions. This package reads requests, sets cookies and maps results to statuses. It needs `"service": true`, `kscript-services` 0.1.0-rc.10 or later and `kscript/http` 0.3.0 or later.

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/oidc": { "path": "kscript-oidc", "service": true }
  }
}
```

The [example site](../../examples/oidc-site/main.kscript) has every route.

| Function | Use |
| --- | --- |
| `begin(request, returnTo)` | `GET /auth/login`. Send `cookies` and move to `location` |
| `finish(request, sameSite)` | `GET /auth/callback`. Send `cookies`, then `landing(returnTo)` |
| `viewer(request)` / `provide(request)` | The signed-in account and the CSRF token |
| `post(request, origin, csrf)` | Check a form post. No `account` means 403 |
| `logout(request, origin, csrf)` | `POST /auth/logout`. Null means 403 |
| `notice(request)` | `POST /auth/account-deleted` (`application/secevent+jwt`) |
| `question(request)` | `POST /auth/data-export` (`application/jwt`) |
| `revoke(subject)` | End every session of an account |

## Cookies

| Cookie | Policy |
| --- | --- |
| `__Host-oidc-login` | `SameSite=Lax`, 10 minutes, one sign-in |
| `__Host-oidc-session` | `SameSite=Strict` by default. Pass `http.SameSite.Lax` to `finish` to change it |

A `Strict` cookie is not sent on the redirect that follows the provider's return. Answer the callback with `landing(returnTo)`, a 200 page that moves on from this site. Use it for sign-out too, so `form-action 'self'` stays as it is. Never pass request input to `landing`.

## Rules

- `origin` is your fixed `https://` origin. The proxy must preserve `Host`, `Origin` and `Sec-Fetch-Site`.
- Rate limit `/auth/login` and the two signed-message routes, for example with [kscript/shared](../kscript-shared/README.md).
- Delete your own data when `notice.event` is `purged`. Its sessions are already gone.
- A 503 tells the sender to retry. Each signed message is accepted once, so make your handling safe to repeat with a new message.
