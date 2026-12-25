# Issue tracker: close an issue with a plain form or a component

A server-rendered page, a team-scoped store and an outbox. Every page works with scripts off. `/cards` also loads the [optional client](../../libraries/kscript-component/README.md#update-in-place-with-the-optional-client). ⚠️ It needs a `kscript` newer than 0.10.0 and the optional [service provider](../../services/README.md).

| File | Holds |
| --- | --- |
| `main.kscript` | Routes, sign-in and the close handler |
| `store.kscript` | The `IssueStore` contract, and `Database`: the scoped read, and the close plus outbox transaction |
| `close.kscript` | `closeIssue`, which decides who may write. It takes any `IssueStore`, so a [fake](../../tests/issue-contract.test.kscript) tests it without a database |
| `views.kscript` | Typed views and the `IssueCard` component. Every slot is escaped |
| `migrate.kscript` | Schema, run as a deployment step |
| `worker.kscript` | The `NotifyClosed` job. Queues outbox rows and delivers each notice once |

| Path | Page |
| --- | --- |
| `/issues/:id` | A hand-written form |
| `/cards/:id` | The `IssueCard` component. Only its `action close()` can be posted |
| `/static/component.js` | The client, from `public/`. Copy it from [the package](../../libraries/kscript-component/client/component.js) and start the server with `--public public` |

`kscript make app tracker --issues` creates this project offline, with the client and the packages in place. ⚠️ It needs a CLI newer than 0.13.0 and a catalogue that has this example.

Both post through one `write` function, so they pass the same checks and the same tests. Removing the `/cards` routes and `IssueCard` leaves the form working.

## Rules the example keeps

| Request | Answer |
| --- | --- |
| Not signed in, wrong CSRF token or another origin | 403 |
| Signed in but not an editor, including a right revoked after the page loaded | 403 |
| No membership, or an issue outside the caller's team | 404 |
| Extra field such as `id`, a malformed revision, or an action the component does not declare | 422 |
| Stale revision, already closed, or the page was shown for another team | 409 with the current page |
| Success | 303 to the page it came from, or the saved card for the client |
| Saved, but the fresh read for the client fails | 503, so the client reads again |

Only success writes. The update and its outbox row commit together.

## Configure

The application has no registration route. Create accounts with `auth.register` in a deployment step and add each one to `members (subject, team, editor)` by its `subject`.

Give each process its own private directory holding its own copy of `kscript-services` and its own `kscript-services.json`, with only these keys.

| Process | Keys | PostgreSQL rights on the application database |
| --- | --- | --- |
| Migration | `database` | Owns the schema |
| Account seeding | `database`, `identity` | `INSERT` on `members` |
| Server | `database`, `identity`, `"crypto": true` | `SELECT` on `members` and `issues`, `UPDATE (locked)` on `members`, `UPDATE` on `issues`, `INSERT` on `outbox` |
| Worker | `database`, `jobs` | `SELECT` and `UPDATE (sent)` on `outbox`, `SELECT` and `INSERT` on `notices` |

PostgreSQL has not been exercised by the check below, so test these rights before deploying.

Set `http.origin` in `kscript.json` to the HTTPS address in front of the server. The proxy must pass `Host` through unchanged, or every request answers 403. The notices table stands in for a notification service. Keep delivery idempotent when you replace it.

A notice that fails three times stays in the failed queue and the worker then exits with an error. Fix the cause and call `queue.retryFailed("notices", id)` for the IDs from `queue.failedIds`.

⚠️ Earlier versions used a queue named `issue-closed`, which this worker never reads. Before replacing the old worker, stop the server, retry its failed jobs with `queue.retryFailed("issue-closed", id)`, and run it until both the queue and its failed list are empty.

## Check

Copy the packages named in [kscript.json](kscript.json) from [libraries](../../libraries) beside the application, then lock. [tests/issues_web.py](../../tests/issues_web.py) does this and exercises the whole flow on the VM and standalone.

```sh
python3 -B tests/issues_web.py /path/to/kscript /path/to/kscript-services
```

Add `--browser` for Chromium with scripts on and off. It needs Node with Playwright, and openssl.

⚠️ Each page with a form sends `Referrer-Policy: same-origin`. With the default `no-referrer`, browsers post `Origin: null` and `kscript/auth` refuses the sign-in.
