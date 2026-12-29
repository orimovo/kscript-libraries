# kscript/oidc-provider

Let other applications sign people in with the accounts of this one (OpenID Connect). Not released: it waits for its security review.

⚠️ Experimental. Known limits: sessions in Redis are not supported; `id_token_hint` is ignored; `prompt=login` and a small `max_age` accept a sign-in up to 60 s old; wrong client secrets are only counted by each service process; disconnected applications are not told of a deletion.

The [provider service](../../services/README.md) keeps consents, codes, tokens and keys. This package reads requests and words the answers. It needs `"service": true`, `kscript/auth`, accounts of `kscript/auth` in the identity file, and sessions kept in that file (not in Redis).

## Settings

In the private settings file of the service. Everything is off without `oidcProvider`.

```json
{
  "identity": "/srv/site/data/accounts.sqlite",
  "oidcProvider": {
    "issuer": "https://account.example.org",
    "keyFile": "/srv/site/keys/provider.pem",
    "signIn": "/login",
    "clients": [{
      "id": "shop",
      "name": "The shop",
      "secretHash": "the SHA-256 of a long random secret, in hex",
      "redirectUris": ["https://shop.example.org/auth/callback"],
      "postLogoutRedirectUris": ["https://shop.example.org/"],
      "trusted": false
    }]
  }
}
```

| Property | Rule |
| --- | --- |
| `issuer` | `https`, or `http` on a loopback address for development. No trailing slash. Every published address comes from it, never from a request |
| `keyFile` | A P-256 private key in PEM that only the service may read, a file and not a link. On Windows a file that others can read is not refused, but the service says so at start, or that it could not check. Every server needs the same files |
| `previousKeyFile` | The key before, still published. To rotate, first give every server the new key as `previousKeyFile`, then swap the two, and drop the old one ten minutes later |
| `clients` | Up to 64. Redirect addresses match exactly. There is no registration over the web |

## A new key

`kscript-services new-key /srv/site/keys/provider.pem` writes a P-256 key that only you can read, and prints its `kid`. It does not print the key. On Windows too: the new file takes no rights from its folder. Run the command as the account that the service runs as, because no other account, SYSTEM included, is given the right to read it.

## Routes

| Route | Function |
| --- | --- |
| `GET /.well-known/openid-configuration` | `discovery()` |
| `GET /oidc/jwks` | `keys()` |
| `GET /oidc/authorize` | `authorize(request)` |
| `POST /oidc/authorize` | `decide(request, origin)` |
| `POST /oidc/token` | `token(request)` |
| `GET /oidc/userinfo` | `userinfo(request)` |
| `POST /oidc/revoke` | `revoke(request)` |
| `GET` and `POST /oidc/logout` | `signOut(request)` |

After a sign-in, go only to `resume(step.back)`: it gives the authorization request back and nothing else, so your sign-in page is no open redirect.

Send the `token` and `userinfo` answers with `Cache-Control: no-store`.

`signOut` asks on a `GET` and signs out only on the checked `POST` of its page. An application that wants the person back sends its `client_id` and a registered `post_logout_redirect_uri`, with `state` if it likes. It has to send `client_id`: an `id_token_hint` is ignored, and many client libraries send only the hint.

With a `page` in the answer, serve it as HTML. Otherwise send `setCookie` with `withSession` and redirect to `location`.

`token` and `revoke` take no cookie and no CSRF token. `consentPage(step, csrf)` is a plain consent page; `csrf` is the token of `kscript/auth`. Serve pages with `routes.html`, which keeps other sites from framing them. After the consent or sign-out form, answer with `routes.html(provider.landing(location))` and status 200 rather than a redirect, which the page's `form-action` policy would stop. Keep the session cookie `Lax`, so that it comes with a person who follows a link from the application.

## Connected applications

| Function | What it does |
| --- | --- |
| `connectedApps(request)` | The applications of the signed-in person, or null for a visitor. Show names as text. A `trusted` one is let in again without asking |
| `disconnectPage(app, csrf, action)` | A plain page that asks first, with the warning below. Its form posts to `action`; answer that with `disconnectApp` |
| `disconnectApp(request, origin)` | For a form with `app` and `csrf`. Ends its consent, codes and tokens |
| `askApp(request, origin, kind)` | The JSON that one application holds: `data_export` or `subscriptions`, at its `exportUri` or `subscriptionsUri` |
| `sendNotice()` | Sends one signed account-deleted notice to a `noticeUri`. Call it from a schedule until it gives `none` |

Deleting an account only keeps the notices, so it never waits for an application. A notice is tried up to 18 times, later each time, for more than seven days. Only the addresses of the settings are called: `https`, a public address, no redirect, 1.5 s and 64 KiB. So an application on this machine or a private network cannot be told, and the service refuses such an address at start.

A person cannot delete their account while an application with a `subscriptionsUri` that they let in answers `{"active": true}`. It answers `{"active": false}` when there is none. Any other answer, or none within 1.5 s, refuses the deletion too; disconnecting that application is the way past one that is gone. `auth.deleteAccount` returns null then, and `auth.closeAccount` says whether the person has a subscription (`subscribed`) or an application did not answer (`unavailable`). The password is checked before any application is asked, and all of them together have 5 s. Disconnecting an application that has a `subscriptionsUri` also skips a subscription that is still running. Show `disconnectPage` before `disconnectApp`, or say the same on a page of your own. Deletion by the application itself, not by the person, asks nobody.

A disconnected application, or one whose consent ran out, is not asked about subscriptions and is not told of a later deletion.

## Rules

| What | Rule |
| --- | --- |
| Flow | Authorization code with PKCE (S256) and `client_secret_basic`. ES256 ID tokens |
| Code | 60 seconds, once. A second use ends what the first gave |
| Access and ID token | 10 minutes. An access token is opaque |
| Refresh token | With `offline_access`. New at each use; a second use of one ends the grant, also when an answer was lost, and the person signs in again. 30 days unused ends it |
| Consent | Asked once for each application and new scope, kept a year at most. A `trusted` application is not asked |
| End of a grant | Signing out of the session it came from, a password change, account deletion and disconnecting. A session that only runs out leaves it |
| A new set of scopes | It replaces the consent before it, so tokens with a scope that is no longer in it end |
| Claims | `sub` is the account subject, the same for every application. `email` only when verified, and nobody unverified is signed in anywhere |
| `prompt=login`, `max_age` | A sign-in of the last 60 seconds counts as fresh, also for `max_age=0` or any `max_age` under 60. An application that needs more checks `auth_time` itself |
| Wrong secrets | After 20 in a minute a wrong one is answered 429. The right one always works |
