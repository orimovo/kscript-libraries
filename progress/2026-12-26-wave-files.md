# Files and the terminal

26 December 2026. Rows 05-007, 05-014, 05-027 and 05-036 of plans/parity in kscript-lang.

| Change | Where |
| --- | --- |
| `terminal.live()`, `terminal.key()` | kscript/terminal 0.1.0-rc.6 |
| `console.progress(done, total, label)` | kscript/console |
| `Info.created`, `io.link(name, to:)` | kscript/io 0.5.1 |

⚠️ Needs the compiler of kscript-lang `feat/wave-files`, which is after 0.18.0. `needs-newer-kscript.txt` cannot name 0.18.0 before it is released: set it when this lands.

Checks, macOS arm64, with that compiler: `python3 -B tests/terminal.py`, `tests/console.py`, `tests/io_files.py`.
