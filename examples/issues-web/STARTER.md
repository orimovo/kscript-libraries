# Issue tracker

Sign in, open an issue and close it. Every page works with scripts off. The optional browser client in `public/` updates one card in place.

## Check it offline

```sh
kscript check --locked
kscript test
```

## What it needs to run

| Grant | Why |
| --- | --- |
| `--service DIR/kscript-services` | Sign-in, the database and the queue. See the [provider guide](https://github.com/orimovo/kscript-libraries/blob/main/services/README.md) |
| `--public public` | Serves `public/component.js`. Everything in that folder is public |
| A listener | `kscript serve` uses `127.0.0.1` only |

1. Set `http.origin` in `kscript.json` to your HTTPS address and run `kscript lock`. Browsers must reach the app through that address, so put a TLS proxy in front. To try it on your own computer, start with `--env local` and open `http://localhost`.
2. Give each process its own folder with its own copy of `kscript-services` and its settings ([keys and database rights](https://github.com/orimovo/kscript-libraries/blob/main/examples/issues-web/README.md#configure)).
3. Run `migrate.kscript` once, then create accounts with `auth.register` and add each to `members`.
4. Start the server, and run `worker.kscript` on a schedule.

```sh
kscript serve --service /private/server/kscript-services --public public --locked
```

Each entry has its own lock. For the migration and the worker, copy the project and run `kscript lock migrate.kscript` or `kscript lock worker.kscript` there.

## Files

| File | Holds |
| --- | --- |
| `main.kscript` | Routes, sign-in and the close handler |
| `close.kscript` | Who may close an issue. `close.test.kscript` tests it with a fake store |
| `store.kscript` | The SQL store. It checks the permission and revision again in the write |
| `views.kscript` | The pages and the `IssueCard` component |
| `migrate.kscript`, `worker.kscript` | Schema, and the notification job |

## Turn the client off

Remove `enhanced: true` from `CardPage` in `views.kscript`. Nothing else changes.
