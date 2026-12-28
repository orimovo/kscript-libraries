# kscript/oidc-provider

Let other applications sign people in with the accounts of this one (OpenID Connect). Not released: it waits for its security review.

The [provider service](../../services/README.md) keeps consents, codes, tokens and keys. This package reads requests and words the answers. It needs `"service": true`, accounts of `kscript/auth` in the identity file, and sessions kept in that file (not in Redis).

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
| `keyFile` | A P-256 private key in PEM that only the service may read. Every server needs the same files |
| `previousKeyFile` | The key before, still published. To rotate, first give every server the new key as `previousKeyFile`, then swap the two, and drop the old one ten minutes later |
| `clients` | Up to 64. Redirect addresses match exactly. There is no registration over the web |

## A new key

Save this as `new-key.kscript`, and run it as `umask 077; kscript run new-key.kscript > /srv/site/keys/provider.pem`. Keys are PKCS8 `PRIVATE KEY` PEM.

```kscript
import "kscript/crypto" as crypto

echo crypto.keyPair().privateKey->reveal()
```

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
| `GET /oidc/logout` | `afterSignOut(request)` |

`token` and `revoke` take no cookie and no CSRF token. A consent page is served with `pageHeaders()`, and `consentPage(step, csrf)` is a plain one; `csrf` is the token of `kscript/auth`. Keep the session cookie `Lax`, so that it comes with a person who follows a link from the application.

## Rules

| What | Rule |
| --- | --- |
| Flow | Authorization code with PKCE (S256) and `client_secret_basic`. ES256 ID tokens |
| Code | 60 seconds, once. A second use ends what the first gave |
| Access and ID token | 10 minutes. An access token is opaque |
| Refresh token | With `offline_access`. New at each use; a second use of one ends the grant, also when an answer was lost, and the person signs in again. 30 days unused ends it |
| Consent | Asked once for each application and new scope, kept a year at most. A `trusted` application is not asked |
| End of a grant | Signing out of the session it came from, a password change, account deletion and disconnecting. A session that only runs out leaves it |
| Claims | `sub` is the account subject, the same for every application. `email` only when verified, and nobody unverified is signed in anywhere |
| `prompt=login` | A sign-in of the last 60 seconds counts |
