# K8: PostgreSQL, Redis and one sign-in

## Done

| Row | What | Tests |
| --- | --- | --- |
| 08-048 | `identity` can be a PostgreSQL address | The identity and `oidc` tests with `KSCRIPT_TEST_IDENTITY` |
| 10-027 | `identitySessions`: sessions in Redis | The same with `KSCRIPT_TEST_SESSIONS=redis`, `tests/kept_sessions.rs` |
| 08-064 | `"accounts": true`: `oidc.signIn` ends in a `kscript/auth` session, `oidc.connect` connects an account | `tests/outside_service.rs`, `tests/oidc.py` |
| 08-021, 08-084, 09-031 | `accounts->changes` and `accounts->passkeys`, to fill a model that the app declares. Only the picked fields come; `deleted` keeps every deletion | `tests/feed_service.rs`, `tests/accounts.test.kscript` |

An account is never connected by its address.

## Next

- Cookie name, after kscript-libraries#336.
- With the next compiler release: set the `kscript` minimum of `kscript/policy`, so that no older compiler takes `before` for one more ability. Not set now, because `kscript/routes` depends on the library.
