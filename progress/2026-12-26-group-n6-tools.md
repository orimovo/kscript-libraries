# Group N6: terminal, files and translation

| Row | What | Test |
| --- | --- | --- |
| 05-013 | `console.table` of `kscript/console`: borders, chosen columns, titles, sides | `tests/console.test.kscript` |
| 05-015 | `console.step` prints DONE or FAIL with the time. A function with rights needs `"handlers": true` | `tests/console.py` |
| 05-017 | `console.markdown` for a terminal | `tests/console.test.kscript` |
| 05-025 | `convert.encodeFor(value, name)` | `tests/fixtures/convert/convert.test.kscript` |
| 05-074 | `convert.decodeText(bytes)`: byte order mark and UTF-16, up to 512 KiB | `tests/fixtures/convert/` |
| 05-006 | `terminal.askAs` with `io.info` asks until a file or folder is there | `tests/terminal.py` |
| 01-080 | `i18n.messages(files)`, `->text`, `->missing` | `libraries/kscript-i18n/src/i18n.test.kscript` |

- `kscript/console` is new, so the reviewed bytes of `kscript/terminal` stay as they are.
- Found on main bd80185f: `list<list<S>>` of a local struct `S` is refused with `KS_TYPE` "Unknown or private type". `console` wraps the inner list in a struct.
- Not tested here: Linux and Windows.
