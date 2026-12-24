# kscript/auth

Accounts for an application: sign-up, sign-in with a password or a mailed link, browser sessions with [values](#keep-values-in-a-session), [tokens for programs](#tokens-for-programs) and [guests](#guests). The [public types](src/types.kscript) use KScript's native `email` boundary. User IDs and session expiry come from the provider.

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

- `register(address, password, name, facts)` returns a user or null for a duplicate or invalid registration. `name` and `facts` are [optional](#what-an-account-holds). Addresses match without ASCII case distinctions. Registration accepts at least `auth.minimumPasswordLength` (15) Unicode characters and at most 1024 UTF-8 bytes. It uses the [Argon2id profile](../kscript-crypto/README.md) internally without granting general crypto access.
- `login(address, password)` returns null for invalid credentials. A successful login issues a new independent session. The default lifetime is `auth.defaultSessionSeconds` (3600 seconds), with a range of 1 to 2592000 seconds. `expiresAt` is a Unix timestamp in milliseconds.
- `user(token)` returns the current user or null, for a session token or a [named token](#tokens-for-programs). The service checks expiration on every lookup. `logout(token)` revokes that token and returns true only when it was active. The database stores a SHA-256 digest of each random 256-bit token. Failed service operations stop execution.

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

fn canPost(request: auth.BrowserRequest, origin: string): bool {
    return auth.verified(auth.browser(request, origin).identity.user)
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
| A handler or guard that asks for `user: auth.User`, as in `group(use: auth.signedIn)` | Any method | GET and HEAD |
| `auth.identify(request, origin, csrf)` | Any method | GET and HEAD. Any other method also needs the exact origin and the `csrf` proof of a page |

- Both credentials in one request are invalid. So is a cookie on a request that another site started.
- `->use(auth.guest)` refuses a person with a live session cookie. A cookie that ended does not keep anybody from the sign-in page.

`identity->owns(storedOwner)` requires a signed-in user and an exact match with the resource's stored subject. Use the authenticated subject to scope queries and writes. Never take the identity or stored owner from a request body. KScript interfaces are structural, so applications must use the value returned by `authenticate` as the source of identity.

`auth.signOut(authorization)` revokes only the presented session and returns false for missing or invalid credentials. End the request after sign-out. An identity contains the user and state only and reflects the time of lookup. Discard it after the request and authenticate again on each subsequent request.

## Browser sessions

The [account example](../../examples/browser-auth/README.md) includes sign-up, login, protected forms, session rotation, sign-out, password changes and recovery. Use the matching HTTP adapter and identity provider. Existing identity databases gain separate browser and recovery tables on open. Existing bearer sessions remain valid until expiry, logout or a password change.

1. Dispatch an accepted `http.Request`. Supply the configured public HTTPS origin, including any nondefault port, in lowercase with no trailing slash. Preserve Host and Origin through a trusted TLS proxy. Never derive this setting from a request.
2. On GET call `auth.browser(request, origin)` once. Check `view.identity->isSignedIn()` or `view.identity->isGuest()`. Reject `State.invalid`. A missing cookie starts an anonymous form session of 15 minutes, or `guestSeconds`. [Nothing is stored](#guests) for it. An unknown, expired or revoked session is invalid and returns a clearing cookie. Malformed or duplicate session cookies and mixed Authorization headers are rejected.
3. Pass `view.setCookie` directly to `http.respond(..., setCookie: view.setCookie)` even when clearing a stale cookie. Only `view.csrf` goes in the hidden form field. Never put the complete view, the cookie or the request into rendered HTML or logs.
4. Send `auth.referrerPolicy` (`same-origin`) as the `Referrer-Policy` of every page that holds such a form, and declare it in the root manifest. See [Referrer-Policy](#referrer-policy).
5. On POST use the decoded form body and reject duplicate or unexpected fields. Call one of the helpers below with `request, origin, csrf` followed by the listed arguments. They check the accepted request, Host, exact Origin, same-origin fetch metadata when present, a live cookie and a session-bound CSRF proof. Supply the submitted proof from the form. Do not substitute a fresh server-side value.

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
| No token, and sent from another site by `Sec-Fetch-Site` or `Origin` | No | No |
| A write with a cookie and no `Origin` | No | No |

Without `to:` a refused request answers 403. With it a program gets 401. `failure: http.unauthorized` sets the status yourself.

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

## Keep values in a session

```kscript
import "kscript/auth" as auth

fn theme(request: auth.BrowserRequest, origin: string, wanted: string): string {
    let session = auth.session(request, origin)
    if session->put("theme", wanted) => session->flash("note", "Theme saved.")
    return session->value("theme", "light")
}
```

| Call | Answer |
| --- | --- |
| `value(key, fallback)` | The text, or `fallback` |
| `put(key, text)` | True when it is kept |
| `flash(key, text)` | As `put`. The value goes at its first read, for a message after a redirect |
| `pull(key, fallback)` | The text, which is then removed |
| `exists(key)`, `forget(key)` | True when it was there |
| `all()`, `flush()` | A map of everything, and how many values it removed |

- The values belong to the session. They stay when `browserRotate` changes the cookie, and a guest's come along at sign-in. They end with the session. A password reset starts a new one.
- A value is text. Keep a list as `items->toJson()` and read it with `->parseJson()`.
- A key has 1 to 64 characters from `a-zA-Z0-9_.-`, and starts with no `_`. A session keeps 32 values, 4,096 bytes each and 16 KiB together.
- The handle uses the cookie of `request`. On a visitor's first page, and right after a sign-in, pass the new cookie: `auth.session(request, origin, view.setCookie)`.
- Without a session, or for a request from another site, `put` is false and `value` gives the fallback.
- Up to 65,536 guests at once can keep values. After that `put` is false for the next guest, and nobody loses anything.

## Guests

```kscript
import "kscript/auth" as auth
import "kscript/sql" as sql

fn signIn(request: auth.BrowserRequest, origin: string, csrf: string, address: email, password: string): string? {
    let done = auth.attempt(request, origin, csrf, address, password)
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

fn make(request: auth.BrowserRequest, origin: string, csrf: string, password: string): string {
    let made = auth.createToken(request, origin, csrf, "deploy", password)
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
| `createToken(request, origin, csrf, name, password, ttlSeconds)` | The signed-in person, with the password | `{id, token, expiresAt}`, or null |
| `token(address, password, name, ttlSeconds)` | A program without a browser | The same |
| `tokens(request, origin)` | The signed-in person, on a GET | `id`, `name`, `createdAt`, `lastUsedAt`, `expiresAt` and `ended` of each. Never the token |
| `revokeToken(request, origin, csrf, id)` | The signed-in person | False for an id that is not theirs |
| `logout(token)` | Whoever holds it | True when it was live |
| `lifetime(token)` | Whoever holds it | `{expiresAt, secondsLeft}`, or null for a token that ended or never was. Also for a token of `login` |

- A token lasts until somebody revokes it, unless `ttlSeconds` or the [operator](../../services/README.md#limit-how-long-tokens-last) sets an end.
- It can do what the person can. There are no smaller rights yet. A token cannot make tokens.
- ⚠️ Changing or resetting the password ends every token. `everywhere` keeps them, unless you add `tokens: true`.
- An account has up to 50 live tokens. The last use is written at most once a minute. A token that ended by itself stays on the list for a week.
- `createToken` asks for the password, because a stolen cookie must not become a lasting token. An account without a password needs a sign-in of at most ten minutes ago.
- `token` counts as a sign-in for the limit on attempts.

## Links by mail

The provider makes the code, stores only its digest and writes the message. No answer to your application holds a code. It sees one only when the person opens the link. Set [`accountMail`](../../services/README.md#mail-links-to-people) in the provider's configuration first.

| To | Ask with | The link opens | Use the code with |
| --- | --- | --- | --- |
| Sign in | `requestLogin(…, address)` | `/sign-in` | `loginWithCode(…, code, ttlSeconds, sameSite, idleSeconds)` |
| Confirm the address | `requestVerification(…)` | `/verify-address` | `verifyAddress(…, code)`, signed in to that account |
| Change the address | `requestAddress(…, address, password)` | `/change-address` | `changeAddress(…, code)`, signed in to that account |
| Choose a new password | `requestRecovery(…, address)` | `/reset-password` | `resetPassword(…, code, password)` |

Each call starts with `request, origin, csrf`, as the other POST helpers. The page of a link shows a button. The POST of that button uses the code. Mail scanners open links, but they press no buttons.

```kscript
import "kscript/auth" as auth
import "kscript/web" as web

fn mailMe(request: auth.BrowserRequest, origin: string, csrf: string, address: email): bool {
    return auth.requestLogin(request, origin, csrf, address)
}

fn signIn(request: auth.BrowserRequest, origin: string, input: web.Validation): string? {
    return auth.loginWithCode(request, origin, input.values.csrf, input.values.code)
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
| ⚠️ The first sign-in by link on an unconfirmed address removes the password and ends all other sessions and tokens | Someone else may have signed up with that address before its owner did |
| `requestAddress` needs the password. The old address gets a notice, and the new one counts only after its code | A stolen cookie is not enough to take an account |
| `requestAddress` is also true for an address of another account, and sends it nothing | As the first rule |

An account can have no password, for example after an import. `requestAddress` and `deleteAccount` then need a sign-in of at most ten minutes ago. `requestRecovery` gives such an account a password.

### A link from webmail

`browser` refuses a page that another site opened, and a `Strict` cookie stays home on such a visit. So check `fromLink` first on the page of a link. Answer with a page that holds one button to the same address. That second visit comes from your own site.

| Visit | `auth.fromLink(request, origin)` |
| --- | --- |
| A link in webmail | True |
| A link in a mail program, a bookmark, your own page | False |
| A frame, a script or a POST from another site | False |

### Send the mail yourself

Without `accountMail`, only the reset works, and the provider leaves the code in `recoveryOutbox` for [a sender of your own](../../examples/browser-auth/README.md#separate-delivery-worker). The other links then throw. A request within 60 seconds keeps the existing reset code. A failed outbox write keeps it too. True does not say that the mail arrived. Slow storage can still affect how long an answer takes, so limit public endpoints and watch the outbox.

## Reach every account

`auth.accounts(key)` is for your own code: an admin page, a clean-up job, a move from another system, or sign-in through another service. It is off until the operator [turns it on](../../services/README.md#give-an-application-powers-over-accounts).

```kscript
import "kscript/auth" as auth
import "kscript/io" as io

fn show() {
    let accounts = auth.accounts(io.readText("accounts.key"))
    echo "{accounts->count()} accounts"
    for user in accounts->list(limit: 100) {
        echo "{user.id}: {user.name}, confirmed: {auth.verified(user)}"
    }
}
```

| Power | Call | Answer |
| --- | --- | --- |
| `read` | `find(id)`, `findAddress(address)`, `findSubject(subject)` | The user, or null |
| | `count()`, `list(after, limit)` | `list` gives up to 100, oldest first. Pass the last `id` as `after` |
| `signIn` | `login(request, origin, id, ttlSeconds, sameSite, idleSeconds)` | A session cookie for a person you identified, or null |
| `manage` | `create(address, password, name, facts, verified)` | The user, or null when the address is taken |
| | `update(id, name, facts)`, `setAddress(id, address)`, `setPassword(id, password)`, `markVerified(id)`, `signOut(id, tokens)` | False when it did not happen |
| | `tokens(id)`, `revokeToken(id, tokenId)` | The [named tokens](#tokens-for-programs) of the account, and false for an unknown one |
| | `delete(id)` | The last record, so you can remove rows of your own by `subject` |
| `import` | `importAccount(address, passwordHash, name, facts, createdAt, verifiedAt)` | `{user, hasPassword}`, or null when the address is taken |

- ⚠️ Whoever has the key has these powers. Read it from a private file, and give the value only to code you trust. Printing it shows no key.
- A missing power or a wrong key throws. No answer holds a password hash, a session or a code.
- Before `login` for an address from another service, check that `verifiedAt` is set. Someone may have signed up with that address without owning it. `subject` is safer to link on.
- `login` takes a GET or POST that comes from your own site. A return from another service needs one more step on your site first.
- `setAddress` counts as unconfirmed. `setPassword` keeps the 15 characters.
- ⚠️ A session of `login` counts as a fresh sign-in. For an account without a password it can make a named token and delete the account. So give `signIn` only to code that may do both.
- `importAccount` keeps an Argon2id hash with this provider's settings (`m=19456,t=2,p=1`). A bcrypt or other hash is dropped, and the person signs in by link or resets the password. A person with a correct but too short password is refused and gets a reset mail.

## Application responsibilities

Passwords and tokens are ordinary KScript strings. Keep them out of logs, source, debug sessions and URLs. Use TLS and apply rate limits. Check `verifiedAt` where it matters who owns the address, and check application permissions separately. See [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) and the [locked integration test](../../tests/identity.test.kscript).

Use the stable `User.subject` for resource ownership across stores. The provider generates a random 256-bit value for each registration. The numeric `id` is local to a single identity database, and a deleted one is not used again. Back up and restore the stores together. A replacement identity database cannot recover links to the old subjects.
