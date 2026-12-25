# A basket for guests

A small shop where a guest fills a basket, signs in and finds it in the account. [main.kscript](main.kscript) has the routes, [basket.kscript](basket.kscript) the table and [pages.kscript](pages.kscript) the HTML. It uses no client script.

| Page | What it shows |
| --- | --- |
| `/` | The basket and the theme of a guest or a person, and a message for one page |
| `/tokens` | Named tokens for programs, with their last use |
| `/api/basket` | One handler for a browser with its cookie and a program with its token |
| `/offers` | Only for a person with a confirmed address |

## Try it

```sh
python3 -B tests/sessions.py /path/to/kscript /path/to/kscript-services
```

The test runs the shop in the VM and as a standalone program, on loopback, with made-up people and SQLite files of its own.

## Run it

1. Copy the four files. Install the packages that [`tests/sessions.py`](../../tests/sessions.py) lists in `WEB`. Add `"service": true` to `kscript/auth` and `kscript/sql`, `"listen": true` to `kscript/routes`, and `"http": {"origin": "https://shop.example", "referrerPolicy": ["same-origin"]}` to the root manifest.
2. Use your own public HTTPS address as `origin`, and put a TLS proxy in front that keeps `Host`, `Origin` and the `Sec-Fetch` headers. To look around on your own computer, run from source with `--env local` and open `http://localhost`.
3. Give the [provider](../../services/README.md) an `identity` and a `database` file.

```sh
kscript lock migrate.kscript
kscript run migrate.kscript --service /srv/shop/provider/kscript-services --locked
kscript lock main.kscript
kscript build main.kscript --out shop --locked
./shop --service /srv/shop/provider/kscript-services --listen 127.0.0.1:8080 --serve --workers 2
```

Then a program can use the shop with a token from `/tokens`:

```sh
curl -H "Authorization: Bearer $TOKEN" https://shop.example.test/api/basket
```
