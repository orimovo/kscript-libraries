# Issue tracker: close an issue with a plain form

A server-rendered page, a team-scoped store and an outbox, with no browser script. It needs a `kscript` newer than 0.7.0 and the optional [service provider](../../services/README.md).

| File | Holds |
| --- | --- |
| `main.kscript` | Routes, sign-in and the close handler |
| `store.kscript` | Scoped read, and the close plus outbox transaction |
| `views.kscript` | Typed views. Every slot is escaped |
| `migrate.kscript` | Schema, run as a deployment step |
| `worker.kscript` | Queues outbox rows and delivers each notice once |

## Rules the example keeps

| Request | Answer |
| --- | --- |
| Not signed in, wrong CSRF token or another origin | 403 |
| Signed in but not an editor, including a right revoked after the page loaded | 403 |
| No membership, or an issue outside the caller's team | 404 |
| Extra field such as `team` or `id`, or a malformed revision | 422 |
| Stale revision or already closed | 409 with the current page |
| Success | 303 to the issue page |

Only success writes. The update and its outbox row commit together.

## Configure

The application has no registration route. Create accounts with `auth.register` in a deployment step and add each one to `members (subject, team, editor)` by its `subject`.

| Process | `kscript-services.json` keys |
| --- | --- |
| Server | `database`, `identity`, `"crypto": true` |
| Migration and worker | `database`, `jobs` |

Set `origin` in `main.kscript` to the HTTPS address in front of the server. The notices table stands in for a notification service. Keep delivery idempotent when you replace it.

## Check

Copy the packages named in [kscript.json](kscript.json) from [libraries](../../libraries) beside the application, then lock. [tests/issues_web.py](../../tests/issues_web.py) does this and exercises the whole flow on the VM and standalone.

```sh
python3 -B tests/issues_web.py /path/to/kscript /path/to/kscript-services
```
