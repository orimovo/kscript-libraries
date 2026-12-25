# Passkeys

A small site where a person signs up and signs in with a passkey and no password, or adds passkeys to an account with a password. [main.kscript](main.kscript) has the routes and [pages.kscript](pages.kscript) the HTML.

| Page | What it shows |
| --- | --- |
| `/` | Sign in and sign up for a guest. The passkeys of a signed-in person, to add, rename and remove |
| `/recover-account` | Asks for the address of an account whose passkey is lost. With the code of the mail: waits, then adds a new passkey |
| `/sign-in` | The link that `/recover-account` mails while the address is not confirmed. It signs in and removes every passkey |
| `/stop-recovery`, `/verify-address` | The pages of the other mailed links |

## Try it

```sh
python3 -B tests/passkeys.py /path/to/kscript /path/to/kscript-services
```

The test runs the site in the VM and as a standalone program, on loopback, with made-up people and a device made of a few lines of Python. With `--browser` it also uses Chromium and its own test device. That needs Node with Playwright, and openssl.

## On your own computer

1. Copy both files, and `client/passkey.js` of [kscript/auth](../../libraries/kscript-auth/README.md#passkeys) to `public/passkey.js`.
2. Install the packages that [`tests/passkeys.py`](../../tests/passkeys.py) lists in `LIBRARIES`, with `"service": true` for `kscript/auth` and `"listen": true` for `kscript/routes`.
3. Put this in `kscript.json`, and run `kscript lock main.kscript --env local`:

```json
{"http": {
    "referrerPolicy": ["same-origin"],
    "contentSecurityPolicy": ["default-src 'none'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"]
}}
```

4. Run `kscript serve main.kscript --env local --service local --public public`, and open `http://localhost:8000`. A passkey does not work at `127.0.0.1`.

For your own address, read [Passkeys](../../services/README.md#passkeys) in the provider's README.
