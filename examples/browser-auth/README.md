# Browser accounts and one-time password recovery

[main.kscript](main.kscript) serves the [HTML forms](forms.kscript) without client scripts. The renderer receives only the sign-in state, CSRF proof and password limits. [deliver.kscript](deliver.kscript) runs as a separate trusted mail sender.

A [`routes` block](../../libraries/kscript-routes/README.md) binds one handler per page. Each handler validates its form's field list. On POST, [`auth.browserPost`](../../libraries/kscript-auth/README.md#browser-sessions) checks the origin, cookie and submitted CSRF proof. Registration, login and recovery then admit only guests, and private actions admit only signed-in users. An invalid session is neither. Cookies reach the reply only through `withSession`, from the string `kscript/auth` issued. The provider rechecks the credential and proof on account changes, so a revoked session cannot rely on an earlier decision.

## Run the isolated test

Use a matching host-enabled KScript CLI and [service provider](../../services/README.md). From the library checkout run the following command.

```sh
python3 -B tests/browser_auth.py /path/to/kscript /path/to/kscript-services
```

Add `--browser` to also sign up, in and out with Chromium. It needs Node with Playwright and openssl.

The test locks both applications and exercises the VM and standalone builds on private loopback. It simulates the proxy's HTTPS Host and Origin headers, manages the secure cookie explicitly and uses a local mail receiver. It checks guest and account access, cross-session and cross-origin denials, password attempt limits, expiry, credential rotation, password changes, code replacement and concurrent redemption. No live mailbox, TLS endpoint or external mail API is needed.

## Serve the account page

Copy [main.kscript](main.kscript) and [forms.kscript](forms.kscript) into the same app directory. Install the matching `kscript/auth`, `kscript/service`, `kscript/html`, `kscript/http`, `kscript/query`, `kscript/router`, `kscript/web`, `kscript/middleware`, `kscript/policy`, `kscript/json` and `kscript/routes` packages. Add `"service": true` to the auth dependency and `"listen": true` to the routes dependency. Add `"http": {"origin": "https://accounts.example", "referrerPolicy": ["same-origin"]}` with your public HTTPS address to the root manifest. Without the policy [browsers cannot post the forms](../../libraries/kscript-auth/README.md#referrer-policy). Set up a TLS proxy that forwards the exact Host, Origin and fetch metadata headers and passes Set-Cookie unchanged. Keep the HTTP listener private.

Place the following settings in the trusted web provider's private `kscript-services.json`. Use absolute locations outside the app's grants. Create the outbox first. Its parent path must stay under trusted control. The provider checks the final directory and rejects symlinks. On Unix use mode 0700 for the directory and 0600 for configuration and messages. On Windows restrict access with ACLs to the service account and administrators. The filesystem must support hard links for exclusive, complete publication.

```json
{
  "identity": "/srv/accounts/data/identity.sqlite",
  "recoveryOutbox": "/srv/accounts/private/outbox"
}
```

```sh
kscript lock main.kscript
kscript build main.kscript --out accounts --locked
./accounts --service /srv/accounts/web/kscript-services --listen 127.0.0.1:8080 --serve --workers 2
```

Open the HTTPS site at `/`. Sign-up and recovery requests return the same accepted response for new and existing addresses. Sign in to view the protected page, rotate the cookie or change the password. For a forgotten password, request the code and paste it into the reset form. Password changes require a fresh login.

The provider [limits password attempts by address](../../services/README.md#limit-password-attempts) across workers. The [accounts example](../accounts/README.md) also confirms addresses. Add access policies, per-client rate limits and monitoring before accepting public registrations. Keep credentials, form bodies, cookies and delivery messages out of logs.

## Separate delivery worker

Give the sender a separate project and provider. Use the [mail manifest](../../libraries/kscript-mail/README.md#try-the-fake) with `kscript/io` added. Set an approved sender address in [deliver.kscript](deliver.kscript) and configure only the matching mail origin on this provider. Keep the sender directory, key and provider inaccessible to the web app. The provider never runs an executable or contacts a mail service for a recovery request.

The operator's dispatcher should perform these steps for each message.

1. Claim one complete `ks-reset-<64 lowercase hex digits>.json` file by atomic rename into an empty private worker slot as `message.json`. Ignore pending files. Use a separate slot for each concurrent sender. Never accept a path from a request.
2. Check `kind` equals `password-reset-v1`, `expiresAt` is a future Unix timestamp in milliseconds and the SHA-256 digest of `code` matches the filename. The remaining `address` field holds the stored recipient. Discard malformed or stale messages. Provision `mail.key` privately in the slot without a trailing newline.
3. Run the locked sender using the mail-only provider and `--read` limited to the slot. The sender submits one plain-text message with the code. Remove the claimed message on acceptance. Bound retries by expiry and handle uncertain outcomes before retrying. API acceptance alone gives no guarantee of inbox delivery.
4. Clean up abandoned claims, pending files and expired messages after interruptions. The identity provider also removes unclaimed messages on replacement, password changes and redemption, and sweeps up to 128 expired rows on startup and each recovery request. A delayed delivery after revocation cannot restore the code.

The dispatcher and scheduling policy belong to the operator. The [test](../../tests/browser_auth.py) demonstrates a disposable dispatcher and an isolated sender with synthetic credentials.
