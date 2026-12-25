# A private reading list

Add a book, ask a worker to calculate the reading time and open the same book as JSON. The [web entry](main.kscript) is a `routes` block with one handler per page, account sessions and ownership checks. After a successful route match, the [browser policy](policies.kscript) rejects Authorization headers on all routes except the public previews. The [model](books.kscript) limits books to 1–10,000 pages. The [page](page.kscript) renders English and French HTML without browser scripts.

Use a developer CLI built with host support, typed library blocks and native slug constants, plus the matching [service provider](../../services/README.md). From the library checkout, try the complete flow with disposable accounts on private loopback.

```sh
python3 -B tests/fullstack.py /path/to/kscript /path/to/kscript-services
```

The [test](../../tests/fullstack.py) simulates the proxy's HTTPS headers and manages the secure cookie explicitly. It runs two accounts through the locked VM and standalone builds. It checks rejected writes, cross-account access, CSRF, escaping, restart persistence, queued work and package replacement. It uses no external network services.

## Preview without a certificate

From the library checkout, copy the app and the packages listed in its [manifest](kscript.json) into a fresh directory. In Bash run these commands.

```bash
app=$(mktemp -d)
cp -R examples/fullstack/. "$app/"
cp -R libraries/kscript-{auth,html,http,i18n,json,middleware,orm,policy,query,queue,router,routes,service,sql,web} "$app/"
cd "$app"
kscript lock
kscript check --locked
kscript serve --locked
```

Visit [the sample shelf](http://127.0.0.1:8000/) or [its French version](http://127.0.0.1:8000/fr). These pages use no service grant. The account link requires the HTTPS setup below. Stop the server with Ctrl+C.

## Run the private shelf

Set `http.origin` in [kscript.json](kscript.json) to the fixed public HTTPS origin. Forward Host, Origin, fetch metadata and cookies unchanged through a trusted TLS proxy. Keep the listener private. Follow the [browser account guidance](../../libraries/kscript-auth/README.md#browser-sessions), including address verification and request limits before opening registration to the public.

Give each process its own trusted provider executable with a private `kscript-services.json` beside it. Use absolute paths outside the project. Use the following configuration for the web provider.

```json
{
  "database": "/srv/books/data/books.sqlite",
  "identity": "/srv/books/data/accounts.sqlite",
  "jobs": "/srv/books/data/jobs.sqlite"
}
```

Configure the migration provider with just `database` and the worker provider with `database` and `jobs`. Use the same paths as above. The worker assumes a trusted queue store dedicated to this app. The server checks book ownership before enqueueing an immutable ID. The worker uses only that ID and never needs session data. Back up and restore all three stores together.

Each entry uses its own dependency graph. Build the worker before locking the web entry. Keep the reviewed locks in separate application directories if you need all three for later builds.

```sh
kscript lock migrate.kscript
kscript run migrate.kscript --service /srv/books/setup/kscript-services --locked
kscript lock worker.kscript
kscript build worker.kscript --out plan-books --locked
kscript lock
kscript serve --service /srv/books/web/kscript-services --workers 2 --locked
```

Open `/shelf` or `/fr/shelf` through the proxy. Register, sign in, add a book and request its reading plan. Run the following command from another terminal in the app directory.

```sh
./plan-books --service /srv/books/worker/kscript-services
```

The [worker](worker.kscript) drains up to 100 ready plans and exits. Refresh the shelf to see the updated reading time. A 41-page book takes three days at 20 pages per day. The shelf shows the ten newest books. Each JSON link opens `/api/books/:id` with the same session. Foreign and missing IDs both return 404.

## Replace the book card

The page imports `example/book-card` as `card`. Its `card {title: title, description: detail}` expression calls the package's ordinary typed `block` export. Change only the dependency path from [card](card/src/index.kscript) to [compact](compact/src/index.kscript) in `kscript.json`. The old lock now fails. Review the replacement and run the following commands.

```sh
kscript lock
kscript tree main.kscript --why example/book-card --locked
kscript serve --locked
```

The preview now shows each book on one line. Both packages escape the title through `kscript/html` and have no service grant.
