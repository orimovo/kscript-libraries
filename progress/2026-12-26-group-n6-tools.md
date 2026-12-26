# Group N6: terminal, files, translation and the HTTP client

| Row | What | Test |
| --- | --- | --- |
| 05-013 | `console.table` of `kscript/console`: borders, chosen columns, titles, sides | `tests/console.test.kscript` |
| 05-015 | `console.step` prints DONE or FAIL with the time. A function with rights needs `"handlers": true` | `tests/console.py` |
| 05-017 | `console.markdown` for a terminal | `tests/console.test.kscript` |
| 05-025 | `convert.encodeFor(value, name)` | `tests/fixtures/convert/convert.test.kscript` |
| 05-074 | `convert.decodeText(bytes)`: byte order mark and UTF-16, up to 512 KiB | `tests/fixtures/convert/` |
| 05-006 | `terminal.askAs` with `io.info` asks until a file or folder is there | `tests/terminal.py` |
| 01-080 | `i18n.messages(files)`, `->text`, `->missing` | `libraries/kscript-i18n/src/i18n.test.kscript` |
| 05-053 | Provider setting `anyPublicOrigin`, off by default. Security | `tests/client_public.rs`, `services/src/client/web.rs`, `tests/client_web.py` |
| 05-076 | Provider setting `proxy` for `kscript/client` only. Security | `tests/client_public.rs`, `tests/client_web.py` |
| 14-127 | Provider setting `logDatabaseErrors`, off by default. Security | `services/src/storage/tests_log.rs` |

- `kscript/console` is new, so the reviewed bytes of `kscript/terminal` stay as they are.
- Found on main bd80185f: `list<list<S>>` of a local struct `S` is refused with `KS_TYPE` "Unknown or private type". `console` wraps the inner list in a struct.
- A request to an unlisted origin is checked on the addresses that the connection then uses, with its own connection pool.
- A wrong password against PostgreSQL 17 in Docker was logged without the password, by hand on macOS.
- `anyPublicOrigin` also refuses the addresses of this machine's interfaces.
- `proxyAuthEnv` needs the host to pass a variable to the provider (11-033).
- `kscript-services` 0.1.0-rc.36. `logDatabaseErrors` does not cover the named `databases` of main yet.
- Left: 11-008 needs chunked upload into mail. 10-099 needs a try against a real RustFS server.
- Not tested here: Linux and Windows, and a real company proxy.
