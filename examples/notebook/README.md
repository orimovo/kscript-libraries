# A private note per account

The [server](main.kscript) demonstrates form validation, routing, registration, login, bearer sessions, parameterized upserts, a typed model and logout. The [migration](migrate.kscript) creates the schema. The client never chooses the owner. The service resolves the authenticated subject on each request. Only guests may register or log in. A malformed, revoked or expired bearer credential grants neither guest nor account access.

The [auth package](../../libraries/kscript-auth/README.md) checks the header and returns a typed identity. The server uses `identity->isGuest()` and `identity->isSignedIn()` before it touches a record. Route declarations use `http.Method`, validation uses `web.Kind` and `auth.minimumPasswordLength`, and responses use [HTTP status constants](../../libraries/kscript-http/src/status.kscript).

Use a developer CLI with the matching preview catalogue and configure an [optional provider](../../services/README.md) with separate `database` and `identity` files. The production server runs from a standalone build. Copy the two scripts to an empty application directory and create `kscript.json` there with `{"schemaVersion":1,"dependencies":{}}`. Install the shared packages first.

```sh
kscript lib add kscript/service@rc
kscript lib add kscript/auth@rc
kscript lib add kscript/sql@rc
kscript lib add kscript/orm@rc
kscript lib add kscript/http@rc
kscript lib add kscript/query@rc
kscript lib add kscript/router@rc
kscript lib add kscript/web@rc
```

Add `"service": true` alongside the existing `path` and `pin` in **each** of the `kscript/auth`, `kscript/sql` and `kscript/orm` dependency records. Retain the pins. Select your own verified provider path.

```sh
provider=/srv/notebook/bin/kscript-services-linux-x64
kscript lib get
kscript lock migrate.kscript
kscript run migrate.kscript --service "$provider" --locked
kscript lock main.kscript
kscript build main.kscript --out notebook --locked
./notebook --service "$provider" --listen 127.0.0.1:8080 --serve --workers 2
```

Each lock operation selects one application entry. Verify and record the migration lock independently for repeatable deployments.

| Method | Path | Input or result |
| --- | --- | --- |
| GET | `/health` | Process health only |
| POST | `/register` | URL-encoded `address` and `password`, 202 for both accepted and duplicate registration |
| POST | `/login` | Same form fields, returns a bearer token |
| POST | `/note` | Authenticated form with a `body` field |
| GET | `/note` | Authenticated plain text, or 404 before the first save |
| POST | `/logout` | Invalidates the presented bearer token |

Supply `Authorization: Bearer <token>` on authenticated routes. Serve behind TLS, rate-limit sign-in and registration, redact credentials from logs, and verify email ownership before enabling public registration. The example omits account recovery, independent authorization policies and production monitoring. Coordinate backups and restores of both stores. Account subjects are random so starting a new identity store cannot reclaim notes by reusing a row number.

The [integration test](../../tests/application.py) installs packages, checks grants and pins, runs migrations twice, verifies both execution backends and tests replacement and restoration of the account store.
