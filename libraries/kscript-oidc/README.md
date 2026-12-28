# kscript/oidc

Sign people in with an OpenID Connect provider. The [provider service](../../services/README.md#sign-in-with-openid-connect) holds the client secret, checks tokens and owns sessions. This package reads requests, sets cookies and maps results to statuses. It needs `"service": true`, `kscript-services` 0.1.0-rc.13 or later and `kscript/http` 0.3.0 or later.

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
| `begin(request, returnTo, prompt, maxAge)` | `GET /auth/login`. Send `cookies` and move to `location`. `prompt` and `maxAge` ask for a [step-up](#step-up-sign-in) |
| `finish(request, sameSite)` | `GET /auth/callback`. Send `cookies`, then `landing(returnTo)`. `authTime` is the provider's last sign-in |
| `viewer(request)` | The signed-in account and the CSRF token |
| `provide(request)` | The account a handler asks for with `user: oidc.Account`. [A write needs the token](#a-handler-that-asks-for-the-account) |
| `post(request, origin, csrf)` | Check a form post. No `account` means 403 |
| `logout(request, origin, csrf)` | `POST /auth/logout`. Null means 403 |
| `notice(request)` | `POST /auth/account-deleted` (`application/secevent+jwt`) |
| `question(request)` | `POST /auth/data-export` (`application/jwt`) |
| `revoke(subject)` | End every session of an account |

## A handler that asks for the account

`fn save(user: oidc.Account, input: Note)` answers 401 unless somebody is signed in. On anything but GET and HEAD the request also has to carry the token of `viewer(request)`, as one form field `csrf` or the header `X-CSRF-Token`, and come from your own origin. You write no check of your own. A form holds it as `<input type="hidden" name="csrf" value="{{@csrf}}">`.

⚠️ Since 0.1.0-rc.5. Before, such a handler also ran for a form without the token. Add the field to each form that posts to one.

## Step-up sign-in

Ask the person to sign in again before a sensitive action with `oidc.begin(request, "/billing", prompt: "login", maxAge: 300)`.

| Option | Rule |
| --- | --- |
| `prompt` | Empty or `login`. Sent to the provider. Anything else throws |
| `maxAge` | 0 to 2592000 seconds. Sent as `max_age`. Anything else throws |

When either is given, `finish` signs nobody in unless the ID token has a numeric `auth_time` that is not in the future or later than the token's own `iat` (60 seconds of skew are allowed) and, for `maxAge`, is at most `maxAge` plus 60 seconds old. For `prompt: "login"` it must be no earlier than the start of this sign-in less 60 seconds, so a session the person already had does not count. A missing, malformed, stale or future claim ends as `Outcome.failed` with no session. Replays fail as for any sign-in: the callback is single use, and the token must be current and carry this sign-in's `nonce`. Without a step-up, `authTime` is set only when the claim is sound.

`finish` then returns `authTime` in Unix seconds. This package does not know your action, so the app still checks, before it allows the action:

1. `account.subject` is the signed-in user's `subject`. A step-up as someone else is not a step-up.
2. `authTime` is at or after the moment your app began the step-up.

Treat `authTime` as the provider's claim, never as input from the request. A provider that never sends `auth_time` cannot step up, which fails closed. The [example site](../../examples/oidc-site/main.kscript) shows the safe pattern: only a signed-in person starts, the start time is kept on the server, and the action opens only when the same `subject` finishes with an `authTime` at or after it. It uses `kscript/shared`, and the callback needs the earlier session cookie, so keep it `Lax`.

## Claims, hints and failures

| You want | Do this |
| --- | --- |
| A picture, locale, groups or roles | Name them in `claims` of the provider's settings. Read `finish(request).claims`, or `oidc.claims(request)` later |
| The provider to fill in an address | `oidc.begin(request, "/", loginHint: address)` |
| The provider's pages in a language | `oidc.begin(request, "/", locales: "da en")` |
| To know why a sign-in failed | Log `finish(request).reason` |

| `reason` | Meaning |
| --- | --- |
| `provider` | The provider answered with an error |
| `callback` | The answer had no usable code |
| `exchange` | The code could not be exchanged: the provider was not reached, or it refused |
| `token` | The ID token did not check out, or a step-up was not met |
| `removed` | The account was purged |
| `unavailable` | The provider could not be asked |

- Claims are kept as they were at the sign-in, 4,096 bytes in all. A claim that would pass that is left out. `email` cannot be named: it has its own field.
- ⚠️ Key records on `subject`, never on a claim that the person can change at the provider.
- A sign-in has ten minutes to finish. The operator may allow up to an hour with [`signInSeconds`](../../services/README.md).
- Needs `kscript-services` 0.1.0-rc.37.

## One sign-in with `kscript/auth`

With `"accounts": true` in the provider's [`oidc` settings](../../services/README.md#sign-in-with-openid-connect), a sign-in here ends in the session of `kscript/auth`: one cookie, `user: auth.User` everywhere and one kind of subject for your records. Start with `oidc.begin` as before and use `oidc.signIn` on the callback.

```kscript fragment
fn callback(request: http.Request): bool {
    let back = oidc.signIn(request)
    return http.respond(request, http.seeOther, location: back.returnTo, setCookie: back.setCookie, cookies: back.cookies)
}
```

| `outcome` | What happened |
| --- | --- |
| `signedIn` | The person is signed in: the account connected to them, or a new one |
| `exists` | An account has the address. An address never connects by itself: the person signs in as before and connects on their account page |
| `refused` | Nobody is connected and the identity provider does not say that the address is verified |
| `connected`, `taken` | The answer to `oidc.connect` |
| `declined`, `expired`, `failed` | As for `finish` |

`oidc.connect(request, csrf, password, returnTo)` starts the connecting of a signed-in account, with the proof that a new passkey asks for. `oidc.connections(request)` lists what is connected and `oidc.disconnect(request, csrf, password)` removes it, unless no password and no passkey would be left.

| Case | What happens |
| --- | --- |
| The provider says the person was deleted | Their sessions and named tokens end and the connection is removed. The account stays |
| `oidc.revoke(subject)` | Also ends the sessions and named tokens of the connected account |
| A mailed link or reset confirms an address for the first time | It removes a connection that was made before, as it removes passkeys |
| `http.sessionSameSite` or `sameSite: Strict` | The callback does not get the session cookie, so `connect` cannot finish |

⚠️ A connected account can be signed in to for as long as the identity provider allows it, whatever happens to the password. The owner of a confirmed address gets a message when one is connected.

## Cookies

| Cookie | Policy |
| --- | --- |
| `__Host-oidc-login` | `SameSite=Lax`, 10 minutes, one sign-in |
| `__Host-oidc-session` | `SameSite=Lax` by default. Pass `http.SameSite.Strict` to `finish`, or set it for the app |

Set it for the whole app in the root manifest. It can only tighten:

```json
{"schemaVersion": 1, "http": {"sessionSameSite": ["Strict"]}}
```

This needs `kscript/http` 0.3.0-rc.3 or later and a `kscript` release that accepts the key.

With `Lax`, a link from another site carries the session. Never change state in a `GET` handler. Cross-site `POST` requests do not carry it, and `post` and `logout` still check the origin and CSRF token.

A `Strict` cookie is not sent on the redirect that follows the provider's return. Answer the callback with `landing(returnTo)`, a 200 page that moves on from this site. Use it for sign-out too, so `form-action 'self'` stays as it is. Never pass request input to `landing`.

## Rules

- `origin` is your fixed `https://` origin. The proxy must preserve `Host`, `Origin` and `Sec-Fetch-Site`.
- Rate limit `/auth/login` and the two signed-message routes, for example with [kscript/shared](../kscript-shared/README.md).
- Delete your own data when `notice.event` is `purged`. Its sessions are already gone.
- A 503 tells the sender to retry. Each signed message is accepted once, so make your handling safe to repeat with a new message.
