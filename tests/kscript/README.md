# Package tests in KScript

Trials of the Python tests, written in KScript. The Python files stay, and CI
runs them.

```sh
bash tests/kscript/run.sh mask KSCRIPT   # or router, i18n, latex, collection_helpers, debug, calendar, codecs
bash tests/kscript/graph.sh KSCRIPT
```

| File | Holds |
| --- | --- |
| `NAME.kscript` | The steps of one test |
| `NAME.json` | Its programs, bad calls and expected output, copied from the Python |
| `harness.kscript` | The commands every test runs on its app |
| `native.kscript` | Runs the built programs. A run cannot start a program that it built, so this is a second run |
| `run.sh` | Stages the app in a temporary folder and grants each built program |

A test script may not set `KSCRIPT_HOME` or `KSCRIPT_ENV` for a program it
starts. The settings are below a temporary `HOME`, and each command gets `--env`.
