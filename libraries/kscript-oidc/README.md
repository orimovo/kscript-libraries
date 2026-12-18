# kscript/oidc

Sessions and signed account messages for sites that sign people in with an OpenID Connect provider. The [provider service](../../services/README.md#sign-in-with-openid-connect) checks tokens and owns sessions. This package reads requests and maps results to statuses. It needs `"service": true` and `kscript-services` 0.1.0-rc.10 or later.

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
| `viewer(request)` / `provide(request)` | The signed-in account and the CSRF token |
| `post(request, origin, csrf)` | Check a form post. No `account` means 403 |
| `notice(request)` | `POST /auth/account-deleted` (`application/secevent+jwt`) |
| `question(request)` | `POST /auth/data-export` (`application/jwt`) |
| `revoke(subject)` | End every session of an account |

## Rules

- `origin` is your fixed `https://` origin. The proxy must preserve `Host`, `Origin` and `Sec-Fetch-Site`.
- Rate limit the two signed-message routes, for example with [kscript/shared](../kscript-shared/README.md).
- Delete your own data when `notice.event` is `purged`. Its sessions are already gone.
- A 503 tells the sender to retry. Each signed message is accepted once, so make your handling safe to repeat with a new message.
