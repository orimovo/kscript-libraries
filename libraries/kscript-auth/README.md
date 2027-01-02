# kscript/auth

Accounts for an application: sign-up, sign-in with a password, a [passkey](#passkeys) or a mailed link, browser sessions with [values](#keep-values-in-a-session), [tokens for programs](#tokens-for-programs) and [guests](#guests). The [public types](src/types.kscript) use KScript's native `email` boundary. User IDs and session expiry come from the provider.

Use a host-enabled KScript build. Declare both `kscript/auth` and `kscript/service` in the application. Add `"service": true` alongside the auth dependency's path. Configure `"identity"` with an absolute path to a new private SQLite file, or the address of a [PostgreSQL database](../../services/README.md#keep-accounts-in-postgresql) that several servers share, in `kscript-services.json` beside the trusted executable. Run the locked app with `--service /absolute/path/to/kscript-services`. Keep the provider, configuration and all database files outside the application's file grants. The provider creates mode 0600 databases on Unix. Identity, jobs and application SQL each require a distinct database.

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

- `register(address, password, name, facts)` returns a user or null for a duplicate or invalid registration. `name` and `facts` are [optional](#what-an-account-holds). Addresses match without ASCII case distinctions. Registration accepts at least `auth.minimumPasswordLength` (15) Unicode characters and at most 1024 UTF-8 bytes. A project can [lower that to 8](../../services/README.md#a-shorter-password-minimum). It uses the [Argon2id profile](../kscript-crypto/README.md) internally without granting general crypto access.
- `login(address, password)` returns null for invalid credentials. A successful login issues a new independent session. The default lifetime is `auth.defaultSessionSeconds` (3600 seconds), with a range of 1 to 2592000 seconds. `expiresAt` is a Unix timestamp in milliseconds.
- `user(token)` returns the current user or null, for a session token or a [named token](#tokens-for-programs). The service checks expiration on every lookup. `logout(token)` revokes that token and returns true only when it was active. The database stores a SHA-256 digest of each random 256-bit token. Failed service operations stop execution.

## Pages with one command

```sh
kscript make app shop
cd shop
kscript make auth
echo 'bootstrap { routes("auth.kscript") }' >> main.kscript
kscript lock main.kscript
kscript serve main.kscript --service local
```

Open `/sign-up` at the address that is shown. The command writes the pages to sign up, sign in, ask for a new password, confirm an address and look after an account. They are files of your project, so change them as you like. The [sign-in chapter](https://kscript.orimovo.co.uk/docs/auth/#the-pages-of-kscript-make-auth) shows `--api`, `--passkeys` and what the command changes in `kscript.json`. The templates are in [`_starter/auth`](../_starter/auth). `python3 -B tests/make_auth.py KSCRIPT SERVICE` uses every page of them, and runs the commands above.

## What an account holds

| Field of `auth.User` | Meaning |
| --- | --- |
| `id`, `address` | The number in this identity file, and the address |
| `subject` | 64 hex digits that never change and are never used again. Key your own rows on it |
| `name` | Up to 200 characters, for display |
| `facts` | A map of up to 16 short texts that your application keeps with the person |
| `createdAt`, `updatedAt` | Unix milliseconds. `createdAt` is null for an account from before `kscript-services` 0.1.0-rc.18 |
| `verifiedAt` | When the person [confirmed the address](#links-by-mail), or null. Only the provider sets it |

```kscript
import "kscript/auth" as auth

fn signUp(address: email, password: string): auth.User? {
    return auth.register(address, password, name: "Jo", facts: {plan: "free"})
}

fn canPost(request: auth.BrowserRequest): bool {
    return auth.verified(auth.browser(request).identity.user)
}
```

- The key of a fact has 1 to 32 characters from `a-z0-9_`. A value has up to 1,024 bytes, and all facts of an account up to 8 KiB together.
- Facts are what your application wrote. Never write what a form says about rights, such as `admin`.
- `group(use: auth.verified)` guards routes for confirmed addresses.

## Request guards

Call `auth.authenticate(authorization)` once per request. Pass the value of a single Authorization header, using `null` for an absent header. The [HTTP adapter](../kscript-http/README.md) lowercases field names, trims outer whitespace and rejects duplicates. Check that the request was accepted before inspecting its headers. A rejected request can have an empty header map.

| Header | `identity.state` | `identity.user` | `identity->isSignedIn()` | `identity->isGuest()` |
| --- | --- | --- | --- | --- |
| Absent | `auth.State.guest` | `null` | false | true |
| Valid bearer session | `auth.State.authenticated` | `auth.User` | true | false |
| Empty, malformed, unknown, expired or revoked | `auth.State.invalid` | `null` | false | false |

The parser accepts the case-insensitive scheme `Bearer`, one space and exactly 64 lowercase hexadecimal characters. Use `isGuest()` for guest-only routes. Negating `isSignedIn()` would admit invalid credentials. For an id of a guest see [Guests](#guests).

### One handler for a browser and a program

| Where | Bearer token | Session cookie |
| --- | --- | --- |
| A handler or guard that asks for `user: auth.User`, as in `group(use: auth.signedIn)` | Any method | [Any method](#the-signed-in-user). A write also needs the proof of a page |
| `auth.identify(request, csrf)` | Any method | The same, with the proof that you pass |

- Both credentials in one request are invalid. So is a cookie on a request that another site started, except a [link that a person opened](#a-link-on-another-site).
- `->use(auth.guest)` refuses a person with a live session cookie. A cookie that ended does not keep anybody from the sign-in page.

`identity->owns(storedOwner)` requires a signed-in user and an exact match with the resource's stored subject. Use the authenticated subject to scope queries and writes. Never take the identity or stored owner from a request body. KScript interfaces are structural, so applications must use the value returned by `authenticate` as the source of identity.

`auth.signOut(authorization)` revokes only the presented session and returns false for missing or invalid credentials. End the request after sign-out. An identity contains the user and state only and reflects the time of lookup. Discard it after the request and authenticate again on each subsequent request.

## Browser sessions

### The address of the site

Browser accounts need the public address, so that a visitor cannot choose whose cookies count. Put it in the root `kscript.json`, then run `kscript lib get` and `kscript lock`, in that order: the lock refuses a changed manifest until then.

```json
{
  "schemaVersion": 1,
  "http": { "origin": "https://shop.example", "referrerPolicy": ["same-origin"] },
  "environments": {
    "staging": { "origin": "https://staging.shop.example" },
    "local": { "default": true }
  }
}
```

| Request | Session cookie |
| --- | --- |
| To this address | Counts |
| To another name or port, whatever `X-Forwarded-Host` says | Counts for nothing: `State.invalid`, 401 |
| To `http://localhost`, `127.0.0.1` or `[::1]` with any port, while you run from source with `--env local` or `--env dev` on the same computer | Counts. A built program never does this |
| Without `origin` and not on localhost | `browser` and the forms throw and name `http.origin`. `user: auth.User` answers 401 |

- A proxy must keep `Host`, `Origin` and the `Sec-Fetch` headers.
- A container counts as another computer. So does a proxy that adds `X-Forwarded-For`, `Forwarded`, `Via` or `X-Real-IP`.
- ⚠️ A tunnel that adds no such header, such as `ssh -R` or the port forwarding of an editor, counts as this computer. Whoever reaches it can use your local accounts.
- On localhost the browser holds `local-8000-kscript` in place of `__Host-kscript`, without `Secure`, because Safari drops the real one there. The port keeps two programs apart. Your code always sees `__Host-kscript`.

### The signed-in user

```kscript
import "kscript/auth" as auth
import "kscript/routes" as routes

interface Rename { name: string }

fn me(user: auth.User): string => "Hello {user.name}"
fn rename(user: auth.User, input: Rename): string => "{user.name} becomes {input.name}"

routes {
    get("/me", me)
    post("/me", rename)
}
```

| Request with a cookie | What it needs |
| --- | --- |
| GET, HEAD | This site. `Sec-Fetch-Site` is absent, `none` or `same-origin` |
| GET of a whole page, by a [link on another site](#a-link-on-another-site) | The person is signed in |
| Any other method | This site, its `Origin`, and the proof `view.csrf` of a page: one form field `csrf`, or the header `X-CSRF-Token` |

- Anything else is 401 and the handler does not run. A `POST`, `PUT`, `PATCH` or `DELETE` from [another site](../kscript-routes/README.md) is 403 before that. Two `csrf` fields, or a field and a header that differ, are no proof.
- A bearer token and a cookie together are 401.
- ⚠️ A form with files over 1 MiB is not read yet when the user is looked up. Send the header with such a form.

### Pages and forms

The [account example](../../examples/browser-auth/README.md) includes sign-up, login, protected forms, session rotation, sign-out, password changes and recovery. Use the matching HTTP adapter and identity provider. Existing identity databases gain separate browser and recovery tables on open. Existing bearer sessions remain valid until expiry, logout or a password change.

1. Dispatch an accepted `http.Request` of `kscript/http` 0.3.0-rc.8 or later. Its `site` says whether it came to the [address of the site](#the-address-of-the-site).
2. On GET call `auth.browser(request)` once. Check `view.identity->isSignedIn()` or `view.identity->isGuest()`. Reject `State.invalid`. On a POST it answers for the form that was sent, by the field `csrf`, so that you can [show a refused form again](https://kscript.orimovo.co.uk/docs/web/#show-a-refused-form-again). A missing cookie starts an anonymous form session of 15 minutes, or `guestSeconds`. [Nothing is stored](#guests) for it. An unknown, expired or revoked session is invalid and returns a clearing cookie. Malformed or duplicate session cookies and mixed Authorization headers are rejected.
3. Pass `view.setCookie` directly to `http.respond(..., setCookie: view.setCookie)` even when clearing a stale cookie. Only `view.csrf` goes in the hidden form field. Never put the complete view, the cookie or the request into rendered HTML or logs.
4. Never send `Referrer-Policy: no-referrer` with a page that holds such a form. See [Referrer-Policy](#referrer-policy).
5. On POST use the decoded form body and reject duplicate or unexpected fields. Call one of the helpers below with `request, csrf` followed by the listed arguments. They check the accepted request, the site, the exact Origin, same-origin fetch metadata when present, a live cookie and a session-bound CSRF proof. Supply the submitted proof from the form. Do not substitute a fresh server-side value.

| Helper | Additional arguments | Success |
| --- | --- | --- |
| `browserPost` | None | A request-scoped `Identity`. Check sign-in and ownership before application writes. |
| `browserRegister` | `address, password, name, facts` | True for both new and duplicate registrations. Guest only. |
| `browserLogin` | `address, password, ttlSeconds, sameSite, idleSeconds` | New cookie. Consumes the anonymous session. The lifetime defaults to 3600 seconds. |
| `attempt` | As `browserLogin` | `{user, setCookie}`, to [move what a guest made](#guests). `attemptCode` is the same for a mailed link. |
| `browserRotate` | None | New signed-in cookie and CSRF proof on the next GET. Preserves the original expiry. |
| `browserLogout` | `everywhere, tokens` | Clearing cookie. Ends this session, or with `everywhere` [all of them](#when-a-session-ends). |
| `createToken`, `revokeToken` | See [tokens for programs](#tokens-for-programs) | The token, or true. |
| `update` | `name, facts` | True. What is left out stays, and `facts` replaces all of them. |
| `deleteAccount` | `password` | Clearing cookie. Deletes the account, its sessions, codes and unsent mail. |
| `closeAccount` | `password` | As `deleteAccount`, with an `outcome` that says why it was refused: `subscribed` or `unavailable` when an application of a [sign-in provider](../kscript-oidc-provider/README.md) holds it back. |
| `changePassword` | `current, password` | Clearing cookie after checking the signed-in user's current password. |
| `requestRecovery` | `address` | Same true result for known, unknown and throttled addresses. Guest only. |
| `resetPassword` | `code, password` | Clearing cookie. Consumes the recovery code and guest session. |

The helpers for [mailed links](#links-by-mail) work in the same way.

For failed validation, the cookie helpers return null, the boolean helpers return false and `browserPost` returns an invalid identity. Provider denial and protocol errors stop execution. On success send the returned cookie through `http.respond` and end the request. The `__Host-kscript` cookie is Secure, HttpOnly, SameSite=Lax by default and scoped to the host and root path. The provider hashes its random 256-bit value and checks the end of the session on every use. Browser and bearer credentials are separate. Both password operations revoke every browser and bearer session, named token and outstanding recovery code for the affected user in the password transaction.

### When a session ends

| Setting | The session ends |
| --- | --- |
| `ttlSeconds` | At a fixed time after the sign-in, whatever happens |
| `idleSeconds: 172800` | Also after two days without a visit. At least 300, and no more than `ttlSeconds` |
| `browserLogout(…, everywhere)` | Now, with every other session, bearer login and unused code of the person. `tokens: true` ends the named tokens too |

`browserRotate` keeps both limits. The provider writes a visit down at most once a minute. A session that ended gives `State.invalid` and a clearing cookie.

| ⚠️ Stays after | What | To end it |
| --- | --- | --- |
| A changed address | Other sessions and named tokens | `browserLogout(…, everywhere, tokens: true)` |
| Any sign-out | Open [web sockets](../kscript-socket/README.md) | `closeAll` with the label of the person |

### Ready guards

```kscript
import "kscript/auth" as auth
import "kscript/http" as http
import "kscript/routes" as routes

fn account(): string => "Your account"
fn signIn(): string => "Sign in"
fn enter(request: http.Request): routes.Redirect => routes.next(request, home)

routes {
    get("/account", account)->use(auth.member, to: signIn)->name(home)
    get("/sign-in", signIn)->use(auth.guest, to: account)
    post("/sign-in", enter)
}
```

`to:` sends a refused browser to that page, and with `next` [back again](../kscript-routes/README.md#send-people-to-the-sign-in-page). Use `auth.guest` for a sign-in page: it opens for everybody without a live session. `auth.visitor` also refuses a broken cookie, so such a browser would go from one page to the other and back.

| Request | `auth.member` | `auth.visitor` |
| --- | --- | --- |
| Signed in, by session cookie or bearer token | Yes | No |
| No cookie and no token | No | Yes |
| Form session of a guest, or a session that ended | No | Yes |
| Cookie and token together, a bad token, a malformed or repeated cookie | No | No |
| No token, and sent from another site by `Sec-Fetch-Site` or `Origin` | Only a signed-in person who opened a [link](#a-link-on-another-site) | No |
| A write with a cookie and no `Origin` | No | No |

Without `to:` a refused request answers 403. With it a program gets 401. `failure: http.unauthorized` sets the status yourself.

- A cookie needs the [address of the site](#the-address-of-the-site). Without it only bearer tokens are members, and only a request without `Origin` is a visitor.
- ⚠️ A guard is not a form proof. A handler that changes something for a cookie still calls `browserPost(request, csrf)`.
- For the user in a handler ask for [`user: auth.User`](#the-signed-in-user).

### Referrer-Policy

⚠️ With `no-referrer` a browser posts `Origin: null`, and every form gets 403. `kscript/http` 0.3.0-rc.7 or later sends `same-origin` on every page, so you write nothing.

- `same-origin` sends nothing to other sites. Your own site sees the full URL, so keep secrets out of URLs.
- With an older `kscript/http`, list `"http": {"referrerPolicy": ["same-origin"]}` in the root `kscript.json` and add `->withHeader("Referrer-Policy", auth.referrerPolicy)` to each page with a form.

### SameSite

The cookie is `Lax` by default. For `Strict`, pass `sameSite: http.SameSite.Strict` to `browser`, `browserLogin` and `browserRotate`, or set it for the whole app in the root manifest. The manifest can only tighten.

```json
{"schemaVersion": 1, "http": {"sessionSameSite": ["Strict"]}}
```

Both need `kscript/http` 0.3.0-rc.3 or later, and the manifest key needs a `kscript` release that accepts it.

Under `Lax` a link on another site carries the cookie.

### A link on another site

Somebody clicks a link to your site in web mail or a chat, while signed in. The page opens as usual, from 0.1.0-rc.21.

| The request | The session cookie |
| --- | --- |
| `GET` with `Sec-Fetch-Site: cross-site` or `same-site`, `Sec-Fetch-Mode: navigate` and `Sec-Fetch-Dest: document`, of a signed-in person | Counts, to read |
| A script, an image, a frame, a prefetch, `HEAD`, or one of these headers missing | Does not count |
| `POST` and every other method that writes | Does not count, also with the proof of a page |
| A guest, or a session that ended | Does not count. No cookie is sent or cleared |

- ⚠️ A `GET` handler must change nothing. Another site can now send a signed-in person to it. Sign-out, delete and confirm belong in a `POST`.
- `auth.session` gives the kept values there and writes nothing. A flashed value waits for the next page of your own site.
- A script cannot set these headers. The provider still notes the visit, so the idle time starts again.
- `"sessionSameSite": ["Strict"]` turns it off: the cookie then stays at home.

## Keep values in a session

```kscript
import "kscript/auth" as auth

struct Basket { items: list<int>, note?: string }

fn add(request: auth.BrowserRequest, id: int): int {
    let session = auth.session(request)
    let basket = session->value("basket", Basket(items: []))
    let items = basket.items->push(id)
    if session->put("basket", Basket(items: items, note: basket.note)) => session->flash("saved", true)
    return items.length
}
```

| Call | Answer |
| --- | --- |
| `value(key, fallback)` | The value, as the type of `fallback`, or `fallback` |
| `put(key, value)` | True when it is kept |
| `flash(key, value)` | As `put`. The value goes at its first read, for a message after a redirect |
| `pull(key, fallback)` | As `value`, and the value is then removed |
| `exists(key)`, `forget(key)` | True when it was there |
| `all()`, `flush()` | A map of everything as plain data, and how many values it removed |

| Value | What happens |
| --- | --- |
| Text, number, bool, null, enum, list, map, struct | Kept as JSON |
| One that does not fit the type of `fallback`, for example after you changed a struct | `fallback`, never an error. The text `"5"` is not the number 5 |
| A hidden or private field, at any depth | `put` and `flash` throw `AuthValue` with the name of the field, and keep nothing |
| A function, or `bytes` | The same |

- The values belong to the session. They stay when `browserRotate` changes the cookie, and a guest's come along at sign-in. They end with the session. A password reset starts a new one.
- A key has 1 to 64 characters from `a-zA-Z0-9_.-`, and starts with no `_`. A session keeps 32 values, 4,096 bytes of JSON each and 16 KiB together. Over a limit `put` is false.
- A text that an older version kept is not JSON, so it reads as `fallback`.
- ⚠️ A list written in place, such as `[1]`, names no type for its items. Declare it first, `let none: list<int> = []`, or use a struct.
- The handle uses the cookie of `request`. On a visitor's first page, and right after a sign-in, pass the new cookie: `auth.session(request, view.setCookie)`.
- Without a session, or for a request from another site, `put` is false and `value` gives the fallback. Behind a [link](#a-link-on-another-site) a signed-in person's values can be read.
- Up to 65,536 guests at once can keep values. After that `put` is false for the next guest, and nobody loses anything.

## Guests

```kscript
import "kscript/auth" as auth
import "kscript/sql" as sql

fn signIn(request: auth.BrowserRequest, csrf: string, address: email, password: string): string? {
    let done = auth.attempt(request, csrf, address, password)
    if done == null => return null
    // One statement for each table with rows of a guest.
    sql.execute("UPDATE items SET owner=$2 WHERE owner=$1", params: [auth.guestId(request).id, done.user.subject])
    return done.setCookie
}
```

| What | How long | What the server keeps |
| --- | --- | --- |
| The form session of `auth.browser` | 15 minutes, or `guestSeconds` up to 30 days | Nothing, until the guest signs in or keeps a value |
| `auth.guestId(request)` | A year in the `__Host-guest` cookie | Nothing. You keep `id` with your own rows |

- `guestId` gives `{id, cookie}`. When `cookie` is there, send it: `response->addCookie(guest.cookie)`. Call it once for a request.
- `id` is 64 hex digits, as `User.subject` is, so one column can hold either. It is a digest of the cookie: whoever reads your rows cannot act as the guest.
- `auth.forgetGuest()` gives the cookie that ends the id, for a shared computer.
- A guest's form session proves itself with a key in the identity file. After a sign-in it is spent, also when somebody kept a copy.

The [basket example](../../examples/basket/README.md) uses all of this.

## Tokens for programs

```kscript
import "kscript/auth" as auth

fn make(request: auth.BrowserRequest, csrf: string, password: string): string {
    let made = auth.createToken(request, csrf, "deploy", password)
    // Show it now. Nothing gives it back.
    return made?.token ?? ""
}

fn left(token: string): string {
    let life = auth.lifetime(token)
    if life == null => return "It has ended."
    return life.secondsLeft == null ? "It has no end." : "{life.secondsLeft} seconds left."
}
```

| Call | Who | Answer |
| --- | --- | --- |
| `createToken(request, csrf, name, password, ttlSeconds)` | The signed-in person, with the password | `{id, token, expiresAt}`, or null |
| `token(address, password, name, ttlSeconds)` | A program without a browser | The same |
| `tokens(request)` | The signed-in person, on a GET | `id`, `name`, `createdAt`, `lastUsedAt`, `expiresAt` and `ended` of each. ⚠️ The times are `datetime` from 0.1.0-rc.31. Never the token |
| `revokeToken(request, csrf, id)` | The signed-in person | False for an id that is not theirs |
| `logout(token)` | Whoever holds it | True when it was live |
| `lifetime(token)` | Whoever holds it | `{expiresAt, secondsLeft}`, or null for a token that ended or never was. Also for a token of `login` |

- A token lasts until somebody revokes it, unless `ttlSeconds` or the [operator](../../services/README.md#limit-how-long-tokens-last) sets an end.
- It can do what the person can. There are no smaller rights yet. A token cannot make tokens.
- ⚠️ Changing or resetting the password ends every token. `everywhere` keeps them, unless you add `tokens: true`.
- An account has up to 50 live tokens. The last use is written at most once a minute. A token that ended by itself stays on the list for a week.
- `createToken` asks for the password, because a stolen cookie must not become a lasting token. An account without a password needs a sign-in of at most ten minutes ago, or its [passkey](#before-a-change).
- `token` counts as a sign-in for the limit on attempts.

## Links by mail

The provider makes the code, stores only its digest and writes the message. No answer to your application holds a code. It sees one only when the person opens the link. Set [`accountMail`](../../services/README.md#mail-links-to-people) in the provider's configuration first.

| To | Ask with | The link opens | Use the code with |
| --- | --- | --- | --- |
| Sign in | `requestLogin(…, address)` | `/sign-in` | `loginWithCode(…, code, ttlSeconds, sameSite, idleSeconds)` |
| Confirm the address | `requestVerification(…)` | `/verify-address` | `verifyAddress(…, code)`, signed in to that account |
| Change the address | `requestAddress(…, address, password)` | `/change-address` | `changeAddress(…, code)`, signed in to that account |
| Choose a new password | `requestRecovery(…, address)` | `/reset-password` | `resetPassword(…, code, password)` |

Each call starts with `request, csrf`, as the other POST helpers. The page of a link shows a button. The POST of that button uses the code. Mail scanners open links, but they press no buttons.

```kscript
import "kscript/auth" as auth
import "kscript/web" as web

fn mailMe(request: auth.BrowserRequest, csrf: string, address: email): bool {
    return auth.requestLogin(request, csrf, address)
}

fn signIn(request: auth.BrowserRequest, input: web.Validation): string? {
    return auth.loginWithCode(request, input.values.csrf, input.values.code)
}
```

The [accounts example](../../examples/accounts/README.md) has all of these pages.

| Rule | Why |
| --- | --- |
| A request for a sign-in or a reset is true for every address, and takes as long | Nobody learns who has an account |
| A sign-in link works only in the browser that asked for it, while its form session lives | A stolen or forwarded link opens nothing. Pass `guestSeconds: 3600` to `browser` on the page that asks, so that the session outlives the link |
| A code works once, for 15 minutes (sign-in, reset) or an hour | The operator can set 5 to 60 minutes |
| One link a minute for each browser, and five of a kind for each account until they end | A mailbox gets at most five sign-in links in 15 minutes. ⚠️ Somebody who keeps asking can hold up the mailed sign-in of an account. The password and a reset still work |
| One reset link a minute for each account, and a new one replaces the last | ⚠️ Somebody who keeps asking can spoil a reset link before its use. Limit these requests by client at the proxy |
| Confirming an address needs the person signed in, on any device | Someone may have signed up with a stranger's address. The stranger's click must not vouch for that account |
| ⚠️ The first sign-in by link on an unconfirmed address removes the password and every passkey, and ends all other sessions, tokens and waiting codes. A reset does the same, and sets a password | Someone else may have signed up with that address before its owner did |
| `requestAddress` needs the password. The old address gets a notice, and the new one counts only after its code | A stolen cookie is not enough to take an account |
| `requestAddress` is also true for an address of another account, and sends it nothing | As the first rule |

An account can have no password, for example after an import. `requestAddress` and `deleteAccount` then need a sign-in of at most ten minutes ago. `requestRecovery` gives such an account a password, unless it has [passkeys](#a-lost-passkey).

### A link from webmail

A person who is signed in needs nothing: [the page opens](#a-link-on-another-site). For anybody else `browser` answers `State.invalid` on such a visit, and a `Strict` cookie stays at home. So ask `browser` first. When it is invalid and `fromLink` is true, answer with a page that holds one button to the same address. That second visit comes from your own site.

| Visit | `auth.fromLink(request)` |
| --- | --- |
| A link in webmail | True |
| A link in a mail program, a bookmark, your own page | False |
| A frame, a script or a POST from another site | False |

### Send the mail yourself

Without `accountMail`, only the reset works, and the provider leaves the code in `recoveryOutbox` for [a sender of your own](../../examples/browser-auth/README.md#separate-delivery-worker). The other links then throw. A request within 60 seconds keeps the existing reset code. A failed outbox write keeps it too. True does not say that the mail arrived. Slow storage can still affect how long an answer takes, so limit public endpoints and watch the outbox.

## Passkeys

A passkey is a fingerprint, a face or a PIN on the person's own device in place of a password. The [passkeys example](../../examples/passkeys/README.md) has every page below. Add [`"passkeys": {}`](../../services/README.md#passkeys) to the provider's configuration first.

````kscript
import "kscript/auth" as auth
import "kscript/html" as html
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

fn page(request: http.Request): web.Response {
    let view = auth.browser(request)
    let options = auth.passkey(request, auth.PasskeyUse.signIn, view.setCookie)
    let form = ```html
<form method="post" action="/sign-in">
  <input type="hidden" data-passkey value="{{@options}}">
  <input type="hidden" name="csrf" value="{{@csrf}}">
  <input type="hidden" name="answer">
  <button>Sign in with a passkey</button>
  <p role="status" data-passkey-status></p>
</form>
<script type="module" src="/static/passkey.js"></script>
```
    let body = html.compose(form, {options: options, csrf: view.csrf}, {})
    return routes.html(body)->withHeader("Referrer-Policy", auth.referrerPolicy)
        ->withHeader("Content-Security-Policy", auth.passkeyPolicy)->withSession(view.setCookie)
}

fn signIn(request: http.Request): web.Response {
    let data = web.read(request)
    if not data.ok => return routes.text("", data.status)
    let input = web.check(data.values, [web.rule("csrf", maxLength: 64), web.rule("answer", maxLength: 8192)])
    if not input.ok => return routes.text("", input.status)
    let done = auth.browserPasskeyLogin(request, input.values.csrf, input.values.answer)
    return done == null ? routes.text("That did not work.", http.forbidden) : routes.text("Welcome.")->withSession(done.setCookie)
}
````

1. Copy [`client/passkey.js`](client/passkey.js) to a folder that you serve. It asks the browser for the passkey, fills `answer` and sends the form. It needs no other script and no JSON address.
2. Send `auth.passkeyPolicy` as the `Content-Security-Policy` of the page, or allow `script-src 'self'` and `connect-src 'self'` in your own. Send `auth.referrerPolicy` as for every form.

| Form | Options for `data-passkey` | On the POST |
| --- | --- | --- |
| Sign up without a password. Has a field `address` | `PasskeyUse.signUp` | `browserPasskeyRegister(…, address, answer, name, facts)` gives `{user, setCookie}` or null |
| Sign in. No address needed | `PasskeyUse.signIn` | `browserPasskeyLogin(…, answer)` gives `{user, setCookie}` or null |
| Add one to the signed-in account | `PasskeyUse.add` | `addPasskey(…, answer, name, password)` |
| Show it again before a change | `PasskeyUse.confirm` | `confirmPasskey(…, answer)` gives the new cookie or null |
| The page of a mailed link for a lost one | `PasskeyUse.recover`, with `code` | `recoverWithPasskey(…, code, answer, name)` gives a clearing cookie or null |

`passkeys(request)` lists them with `id`, `name`, `createdAt`, `lastUsedAt` and `synced`. `renamePasskey(…, id, name, password)` and `removePasskey(…, id, password)` change one. An account holds 20.

### Before a change

A stolen cookie must not add or remove a way in. `proofNeeded(request)` says what the person has to show before adding, renaming or removing a passkey, `requestAddress`, `createToken` and `deleteAccount`.

| `proofNeeded` | Show |
| --- | --- |
| `Proof.none` | Nothing. A passkey was shown, or the person signed in, within ten minutes |
| `Proof.password` | The password field of the form. A passkey through `confirmPasskey` also counts |
| `Proof.passkey` | The form of `PasskeyUse.confirm`. The account has no password |
| `Proof.signIn` | Nobody is signed in, or a new sign-in is needed |

The account gets a mail when a passkey is added or removed. The last passkey of an account without a password cannot be removed.

### A lost passkey

| The account has only passkeys, and its address is | What a mailed link does |
| --- | --- |
| Confirmed | Nothing. `requestLogin` and `requestRecovery` mail a hint without a code, and `requestPasskeyRecovery` starts the slow way below |
| ⚠️ Not confirmed yet | A sign-in link or a reset opens it at once, for whoever reads the mail. It removes every passkey, session, token and waiting code, and confirms the address. `requestPasskeyRecovery` mails the sign-in link too, so have a [page for that link](#links-by-mail) too |

Your page gets the same answer in every case, and nobody learns which one it was. Ask people to confirm their address: until then they lose their passkeys with the first link that they use. The name and the facts of the account stay, so do not trust what a stranger may have written there.

⚠️ Two more things stay after such a link, because only your program knows them: open [web sockets](../kscript-socket/README.md), and rows of your own with the `subject`, such as a connected Google account. Let people connect one only once `auth.verified` is true.

1. `requestPasskeyRecovery(…, address)` gives a cookie to send, the same for every address. This way is for a [confirmed address](#links-by-mail).
2. The mail has two links. The one to go on works after 24 hours, for 24 hours, once, and only in the browser that asked. The other one stops it, from any browser. Signing in with the passkey stops it too. ⚠️ If the owner does neither, whoever can read the mailbox gets in after the wait.
3. `recoveryWait(request, code)` gives the seconds until the link works, 0 when it does, and null for a wrong one. Then show the form of `PasskeyUse.recover`.
4. `recoverWithPasskey` adds the new passkey, and ends every session and token of the account. The person signs in with it.

- One question at a time: while a link waits or works, the next one sends no mail. After a stop nobody can ask until that link would have ended, except the browser that stopped it, while its page is open. So a stranger who always asks first keeps nobody out.
- ⚠️ The lost passkey still works. Let the person remove it from the list.
- An account with a password gets the usual reset link in place of this. A new password keeps the passkeys, so show the list after a reset too.

| Limit | |
| --- | --- |
| A wrong, old, used or foreign answer | Always null or false. Do not tell the person which |
| Sign-up with an address that has an account | Null too. ⚠️ Somebody with a sound passkey can still conclude from it that the address is taken |
| The options | Work for five minutes and once. The script fetches the page again for new ones |
| Browsers without passkeys, or without JavaScript | Offer another way in, such as a password |
| Somebody signs up with a stranger's address and a passkey | The owner asks for a sign-in link or a reset and has the account. Every passkey, session and token of the stranger ends. ⚠️ Somebody who keeps asking, or keeps signing out everywhere, can [hold up that link](#links-by-mail). It never opens the account for them |
| A bearer session of `login` | It has no proof. Use `addPasskey` and the others from a browser session |
| Left out | A passkey as a second step after a password, backup codes, one passkey for several sites |

Words of your own: listen for `passkeyproblem` on the form and call `preventDefault()`. `event.detail.reason` is `unsupported`, `cancelled`, `exists`, `old` or `failed`.

## Reach every account

`auth.accounts(key)` is for your own code: an admin page, a clean-up job, a move from another system, or sign-in through another service. It is off until the operator [turns it on](../../services/README.md#give-an-application-powers-over-accounts).

```kscript
import "kscript/auth" as auth
import "kscript/io" as io

fn show() {
    let accounts = auth.accounts(io.readText("accounts.key"))
    echo "{accounts->count()} accounts"
    for account in accounts->list(limit: 100) {
        echo "{account.id}: {account.name}, confirmed: {account.verifiedAt != null}"
    }
}
```

Each call answers with an `auth.Account`: the number, the subject, and the fields that `accounts.fields` of the provider names. Any other field is null, and a key sees none until the operator names them. `findAddress` needs `email`.

Keep what belongs to your application in a model of its own, keyed on `subject`. `facts` is shared by every application on the same accounts.

| Power | Call | Answer |
| --- | --- | --- |
| `read` | `find(id)`, `findAddress(address)`, `findSubject(subject)` | The account, or null |
| | `findSubjects(subjects)` | The accounts of up to 100 subjects, such as those of a page of your own rows |
| | `changes(after, limit)` | The accounts that are new or changed, to [copy into a model](#copy-accounts-into-a-model-of-your-own) |
| | `passkeys(id)` | The names and times of the account's passkeys. Only with `passkeys` in `accounts.fields` |
| | `deleted(after, limit)` | The subjects of deleted accounts, oldest first. Pass the last `position` as `after` |
| | `count()`, `list(after, limit)` | `list` gives up to 100, oldest first. Pass the last `id` as `after` |
| `signIn` | `login(request, id, ttlSeconds, sameSite, idleSeconds)` | A session cookie for a person you identified, or null |
| `manage` | `create(address, password, name, facts, verified)` | The account, or null when the address is taken |
| | `update(id, name, facts)`, `setAddress(id, address)`, `setPassword(id, password)`, `markVerified(id)`, `signOut(id, tokens)` | False when it did not happen |
| | `tokens(id)`, `revokeToken(id, tokenId)` | The [named tokens](#tokens-for-programs) of the account, and false for an unknown one |
| | `delete(id)` | The last record, so you can remove rows of your own by `subject` |
| `import` | `importAccount(address, passwordHash, name, facts, createdAt, verifiedAt, keepOldHash:, id:)` | `{user, hasPassword, droppedHash}`, or null when the address or the number is taken |

- ⚠️ Whoever has the key has these powers. Read it from a private file, and give the value only to code you trust. Printing it shows no key.
- A missing power or a wrong key throws. No answer holds a password hash, a session or a code.
- Before `login` for an address from another service, check that `verifiedAt` is set. Someone may have signed up with that address without owning it. `subject` is safer to link on.
- `login` takes a GET or POST that comes from your own site. A return from another service needs one more step on your site first.
- `setAddress` counts as unconfirmed. `setPassword` keeps the [password minimum](../../services/README.md#a-shorter-password-minimum).
- ⚠️ A session of `login` counts as a fresh sign-in. For an account without a password it can make a named token and delete the account. So give `signIn` only to code that may do both.
- `importAccount` keeps an Argon2id hash with this provider's settings (`m=19456,t=2,p=1`). With `keepOldHash: true` it also keeps [an older Argon2 or bcrypt hash](#accounts-of-another-system). Another hash is dropped, and the person signs in by link or resets the password. A person with a correct password that is shorter than the minimum is refused and gets a reset mail.

## Copy accounts into a model of your own

A relation or a join needs a table of yours. Keep in it the fields you want, and fill it from the feed: the operator names those fields in `accounts.fields`, and nothing else comes. The provider keeps the accounts and every credential, and writes nothing to your database.

```kscript fragment
orm Member { id: orm.Id, subject: string(unique), name: string = "" }
orm Sync(table: "syncs") { id: orm.Id, changed: int = 0, deleted: int = 0 }

fn copy(accounts: auth.Accounts, at: Sync) {
    let changed = accounts->changes(after: at.changed, limit: 100)
    if changed == null {
        // Another store, or a backup put back: start over.
        Member->where(.id > 0)->deleteAll()
        Sync->update(at.id, changed: 0, deleted: 0)
        return
    }
    for change in changed ?? [] {
        let account = change.account
        let held = Member->findBy(subject: account.subject)
        if held == null {
            Member->create(subject: account.subject, name: account.name ?? "")
        } else {
            Member->update(held.id, name: account.name ?? "")
        }
        Sync->update(at.id, changed: change.position)
    }
    for gone in accounts->deleted(after: at.deleted, limit: 100) {
        Member->where(subject: gone.subject)->deleteAll()
        Sync->update(at.id, deleted: gone.position)
    }
}
```

Run it from a schedule or a job. Records of yours point at `Member`, and `auth.User.subject` finds the signed-in person's row.

| Case | What the feed does |
| --- | --- |
| A new account, another name, facts or address, confirmed, a passkey added, renamed or removed | The account comes again, at its latest change |
| A password, a sign-in, a passkey that was used | Nothing |
| A change of something that the key does not see | The account comes again too. An application that picked only `name` learns that something else changed, such as the address or the passkeys, but not what |
| A deleted account | It is in `deleted`, which keeps every deletion with no end, so a copy that was away for long still learns of it |
| You add a field to `accounts.fields` | Read again from 0 |
| A backup of the store was put back | A position ahead of the store gives null. Read again from 0, also after a restore that you know of |

## Application responsibilities

Passwords and tokens are ordinary KScript strings. Keep them out of logs, source, debug sessions and URLs. Use TLS and apply rate limits. Check `verifiedAt` where it matters who owns the address, and check application permissions separately. See [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) and the [locked integration test](../../tests/identity.test.kscript).

Use the stable `User.subject` for resource ownership across stores. The provider generates a random 256-bit value for each registration. The numeric `id` is local to a single identity database, and a deleted one is not used again. Back up and restore the stores together. A replacement identity database cannot recover links to the old subjects.

## Easy passwords

The provider asks for 15 characters (or your [`passwordMinimum`](../../services/README.md#a-shorter-password-minimum), then pass `minimum:` here) and nothing else. `passwordStrength` says what else makes one easy to guess, so your form can tell the person before it registers or changes a password.

```kscript
import "kscript/auth" as auth

fn advice(password: string, address: string): list<string> {
    var lines: list<string> = []
    for problem in auth.passwordStrength(password, personal: [address]).problems {
        lines = lines->push(match problem {
            auth.PasswordProblem.short => "Use 15 characters or more."
            auth.PasswordProblem.long => "Use fewer characters."
            auth.PasswordProblem.common => "These are words that attackers try first."
            auth.PasswordProblem.repeated => "Do not repeat one piece."
            auth.PasswordProblem.sequence => "Do not use a row of the keyboard or the alphabet."
            auth.PasswordProblem.personal => "Leave your name and address out."
        })
    }
    return lines
}

echo advice("passwordpassword", "sam@example.test")
```

| Field | Meaning |
| --- | --- |
| `score` | 0, guessed at once, to 4 |
| `problems` | Empty when nothing was found |

⚠️ It knows common words, keyboard rows and repeats, not every leaked password. A score of 4 is no proof. It does not change what the provider accepts.

## Accounts of another system

```text
accounts->importAccount(row.email, row.password, row.name,
    createdAt: row.createdAt, keepOldHash: true, id: row.id)
```

`droppedHash` is true when a hash was given and not kept. Count them, so that nobody finds out at sign-in:

```kscript fragment
var dropped = 0
for row in rows {
    let done = accounts->importAccount(row.email, row.password, keepOldHash: true)
    if done?.droppedHash ?? false { dropped += 1 }
}
if dropped > 0 { echo "{dropped} password hashes were dropped. Their owners sign in by link or reset the password. A hash of another system is kept only with keepOldHash: true" }
```

| Argument | Effect |
| --- | --- |
| `keepOldHash: true` | Keeps an `argon2id` or `argon2i` hash (version 19) up to `m=65536`, `t=4`, `p=4`, or a bcrypt hash (`$2a$`, `$2b$`, `$2y$`) up to cost 12. The first sign-in replaces it with this provider's own `argon2id` |
| `id:` | The account keeps its number, so records of yours still point at it. Import the lowest first: a number that was given once, or a lower one, gives null |

- While imported hashes remain, a sign-in can answer `429` with `Retry-After`. Nothing was checked or counted, so ask again. More workers allow [more sign-ins at once](../../services/README.md#sign-ins-while-imported-hashes-are-held).
- Use `kscript/auth` 0.1.0-rc.24 or later with `kscript-services` 0.1.0-rc.39.
- Import as few kinds of hash as you can: the same algorithm and costs throughout. Many costly kinds can stop sign-ins.
- Put a sign-in limit at your proxy when you import old hashes. See [the attempt limits](../../services/README.md#limit-password-attempts).
- bcrypt reads only the first 72 bytes of a password. An account with a bcrypt hash whose password is longer is not taken over: it gets a reset mail, like a password that is too short.
- A password shorter than 15 characters needs [`passwordMinimum`](../../services/README.md#a-shorter-password-minimum), or its owner resets it.
- The `subject` of an account is always new. Keep the old one in `facts` if you need it.

