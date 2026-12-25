# Accounts with mailed links

A small site where a person signs up, signs in with a password or a mailed link, confirms and changes the address, signs out everywhere and deletes the account. [main.kscript](main.kscript) has the routes and [pages.kscript](pages.kscript) the HTML. It uses no client script.

| Page | What it shows |
| --- | --- |
| `/` | Forms for a guest, or the account |
| `/sign-in`, `/verify-address`, `/change-address`, `/reset-password` | The page of a mailed link. Its button uses the code. To confirm or change an address, sign in first |
| `/members` | Only for a person with a confirmed address |

## Try it

```sh
python3 -B tests/accounts.py /path/to/kscript /path/to/kscript-services
```

The test runs the site in the VM and as a standalone program, on loopback, with made-up people and a mail service of its own. With `--browser` it also opens a link from another site in Chromium. That needs Node with Playwright, and openssl.

## Run it

1. Copy both files. Install the packages that [`tests/accounts.py`](../../tests/accounts.py) lists in `WEB`. Add `"service": true` to `kscript/auth`, `"listen": true` to `kscript/routes`, and `"http": {"origin": "https://accounts.example", "referrerPolicy": ["same-origin"]}` to the root manifest.
2. Use your own public HTTPS address as `origin`, and put a TLS proxy in front that keeps `Host`, `Origin` and the `Sec-Fetch` headers.
3. Set up the provider for [links by mail](../../services/README.md#mail-links-to-people), with the same address as `site`. While you develop with `--env local` that can be `http://localhost:8000` without `sendgrid`: the messages stay in the outbox.

```sh
kscript lock main.kscript
kscript build main.kscript --out accounts --locked
./accounts --service /srv/accounts/provider/kscript-services --listen 127.0.0.1:8080 --serve --workers 2
```

Read the [rules of the links](../../libraries/kscript-auth/README.md#links-by-mail) before you change a page, and limit requests by client at the proxy.
