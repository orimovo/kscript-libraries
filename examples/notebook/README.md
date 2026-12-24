# A private note per account

The [server](main.kscript) demonstrates registration, login, bearer sessions, a private note, an escaped edit form and logout. The [migration](migrate.kscript) creates and verifies the schema.

The [auth package](../../libraries/kscript-auth/README.md) checks the header and returns a typed identity. A [routes block](../../libraries/kscript-routes/README.md) groups routes by access with lazy guards, and each handler declares only what it uses, such as `user: auth.User` and `request: http.Request`. Health is public, registration and login require a guest, and the note, editor and logout require a signed-in account. A malformed, revoked or expired bearer credential grants neither guest nor account access.

The [`Note` model](note.kscript) has the owner as its key. Every call of the [ORM](../../libraries/kscript-orm/README.md) takes that key from the signed-in account, so a client can never name another owner. A note that is not there is `NotFound`, which the routes answer with 404. API and form writes share the same field rules.

Use a developer CLI from KScript 0.17.0 with the matching preview catalogue and configure an [optional provider](../../services/README.md) with separate `database` and `identity` files outside the project. Add `"crypto": true` to the provider configuration for the form token. From the library checkout, generate a fresh app, run its starter tests, then replace the greeting with the notebook and install its dependencies.

```sh
kscript make app my-notebook
cd my-notebook
kscript check main.kscript --locked
kscript test
cp ../examples/notebook/*.kscript .
kscript lib add kscript/service@rc
kscript lib add kscript/auth@rc
kscript lib add kscript/crypto@rc
kscript lib add kscript/sql@rc
kscript lib add kscript/orm@rc
kscript lib add kscript/migration@rc
kscript lib add kscript/database@rc
kscript lib add kscript/http@rc
kscript lib add kscript/query@rc
kscript lib add kscript/router@rc
kscript lib add kscript/web@rc
kscript lib add kscript/middleware@rc
kscript lib add kscript/policy@rc
kscript lib add kscript/json@rc
kscript lib add kscript/routes@rc
kscript lib add kscript/html
kscript lib add kscript/view@rc
kscript lib add kscript/component@rc
```

Add `"service": true` alongside the existing `path` and `pin` in **each** of the `kscript/auth`, `kscript/crypto`, `kscript/sql`, `kscript/orm` and `kscript/database` dependency records. Retain the pins. Select your own verified provider path.

```sh
provider=/srv/notebook/bin/kscript-services-linux-x64
kscript lib get
kscript lock migrate.kscript
kscript run migrate.kscript --service "$provider" --locked
kscript lock main.kscript
kscript build main.kscript --out notebook --locked
./notebook --service "$provider" --listen 127.0.0.1:8080 --serve --workers 2
```

Each lock operation selects one application entry. Verify and record each lock independently. The [rollback](rollback.kscript) uses the same [migrations](schema.kscript) and **deletes all notes**. Stop the server and back up the database first. Use `kscript lock rollback.kscript` followed by `kscript run rollback.kscript --service "$provider" --locked` to reverse the migration.

| Method | Path | Input or result |
| --- | --- | --- |
| GET | `/health` | Process health only |
| POST | `/register` | URL-encoded `address` and `password`, 202 for both accepted and duplicate registration |
| POST | `/login` | Same form fields, returns a bearer token |
| POST | `/note` | Create with a URL-encoded `body` field, 409 if present |
| GET | `/note` | Authenticated plain text, or 404 before the first save |
| PUT | `/note` | Update with a URL-encoded `body` field, 404 if absent |
| DELETE | `/note` | Remove the note with an empty request body, 404 if absent |
| GET | `/editor` | Escaped edit form for the current note |
| POST | `/editor` | Submit the form's `_action`, `_token` and `body` to update the note |
| POST | `/logout` | Invalidates the presented bearer token |

Supply `Authorization: Bearer <token>` on **every** private request, including both requests to `/editor`. A client must attach this header itself. The example does not authenticate cookies. The [input form](../../libraries/kscript-component/README.md) uses a session-specific CSRF token derived with SHA-256 from a fixed form label and the verified random credential. The form token can be reused while the session remains valid. Neither the credential nor its stored digest appears in the page. Successful note writes return 204.

The provider applies [password attempt limits by address](../../services/README.md#limit-password-attempts). Serve behind TLS, apply per-client limits, redact credentials from logs, and verify email ownership before enabling public registration. The example omits account recovery, independent authorization policies and production monitoring. Coordinate backups and restores of both stores. Account subjects are random so starting a new identity store cannot reclaim notes by reusing a row number.

Run `python3 -B tests/application.py /path/to/kscript /path/to/kscript-services` from the library checkout. The [integration test](../../tests/application.py) checks installation, grants, pins, migrations, rollback, CRUD, rejected writes, escaping, CSRF and account-store replacement on the VM and standalone executable.
