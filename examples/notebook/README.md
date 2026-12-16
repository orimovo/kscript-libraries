# A private note per account

The [server](main.kscript) demonstrates registration, login, bearer sessions, a typed `Note` model, an escaped edit form and logout. The [migration](migrate.kscript) creates and verifies the schema. The client never chooses the owner. Every read, update and deletion uses the authenticated subject as its key. Only guests may register or log in. A malformed, revoked or expired bearer credential grants neither guest nor account access.

The [auth package](../../libraries/kscript-auth/README.md) checks the header and returns a typed identity. The server uses `identity->isGuest()` and `identity->isSignedIn()` before it touches a record. Route declarations use `http.Method`, validation uses `web.Kind` and `auth.minimumPasswordLength`, and responses use [HTTP status constants](../../libraries/kscript-http/src/status.kscript).

Use a developer CLI with the matching preview catalogue and configure an [optional provider](../../services/README.md) with separate `database` and `identity` files outside the project. Add `"crypto": true` to the provider configuration for the form token. From the library checkout, generate a fresh app, run its starter tests, then replace the greeting with the notebook and install its dependencies.

```sh
kscript new --app my-notebook
cd my-notebook
kscript check main.kscript --locked
kscript test
cp ../examples/notebook/*.kscript .
kscript lib add kscript/service@rc
kscript lib add kscript/auth@rc
kscript lib add kscript/crypto@rc
kscript lib add kscript/sql@rc
kscript lib add kscript/orm@rc
kscript lib add kscript/http@rc
kscript lib add kscript/query@rc
kscript lib add kscript/router@rc
kscript lib add kscript/web@rc
kscript lib add kscript/html
kscript lib add kscript/live@rc
```

Add `"service": true` alongside the existing `path` and `pin` in **each** of the `kscript/auth`, `kscript/crypto`, `kscript/sql` and `kscript/orm` dependency records. Retain the pins. Select your own verified provider path.

```sh
provider=/srv/notebook/bin/kscript-services-linux-x64
kscript lib get
kscript lock migrate.kscript
kscript run migrate.kscript --service "$provider" --locked
kscript lock main.kscript
kscript build main.kscript --out notebook --locked
./notebook --service "$provider" --listen 127.0.0.1:8080 --serve --workers 2
```

Each lock operation selects one application entry. Verify and record each lock independently. The [rollback](rollback.kscript) uses the same [plan](schema.kscript) and **deletes all notes**. Stop the server and back up the database first. Use `kscript lock rollback.kscript` followed by `kscript run rollback.kscript --service "$provider" --locked` to reverse the migration.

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

Supply `Authorization: Bearer <token>` on **every** private request, including both requests to `/editor`. A client must attach this header itself. The example does not authenticate cookies. The [live form](../../libraries/kscript-live/README.md) uses a session-specific CSRF token derived with SHA-256 from a fixed form label and the verified random credential. The form token can be reused while the session remains valid. Neither the credential nor its stored digest appears in the page. Successful note writes return 204.

Serve behind TLS, rate-limit sign-in and registration, redact credentials from logs, and verify email ownership before enabling public registration. The example omits account recovery, independent authorization policies and production monitoring. Coordinate backups and restores of both stores. Account subjects are random so starting a new identity store cannot reclaim notes by reusing a row number.

Run `python3 -B tests/application.py /path/to/kscript /path/to/kscript-services` from the library checkout. The [integration test](../../tests/application.py) checks installation, grants, pins, migrations, rollback, CRUD, rejected writes, escaping, CSRF and account-store replacement on the VM and standalone executable.
