# K8: PostgreSQL, Redis and one sign-in

## Done

| Row | What | Tests |
| --- | --- | --- |
| 08-048 | `identity` can be a PostgreSQL address | The identity and `oidc` tests with `KSCRIPT_TEST_IDENTITY` |
| 10-027 | `identitySessions`: sessions in Redis | The same with `KSCRIPT_TEST_SESSIONS=redis`, `tests/kept_sessions.rs` |
| 08-064 | `"accounts": true`: `oidc.signIn` ends in a `kscript/auth` session, `oidc.connect` connects an account | `tests/outside_service.rs`, `tests/oidc.py` |

An account is never connected by its address.

## Next

- Accounts and passkeys as app models (08-021, 08-084, 09-031): the app declares a model with the fields it wants, and a change feed fills it. Only the picked fields are in the feed, and a deletion reaches an app that was away for long, or the feed tells it to read everything again.
- Cookie name, after kscript-libraries#336.
- With the next compiler release: set the `kscript` minimum of `kscript/policy`, so that no older compiler takes `before` for one more ability. Not set now, because `kscript/routes` depends on the library.
