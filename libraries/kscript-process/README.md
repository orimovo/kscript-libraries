# Run other programs

`kscript/process` starts programs that you grant by name, gives them input, a folder and variables, and hands back what they print. Only the application itself can use it.

```kscript
import "kscript/process" as process

let result = process.run(args: ["--version"])
if result.code != 0 => throw Process "Version command failed"
echo result.output
```

```sh
kscript main.kscript --exec /opt/tools/report
```

Nothing runs without a flag. A built program takes the same flags.

## Several programs

```kscript
import "kscript/process" as process

let found = process.run(["log", "--format=%s"], program: "git", folder: "site")
let sorted = process.run([], program: "sort", input: found.output)
echo sorted.output->trim()

process.run(["status"], program: "git", folder: "site", env: {LANG: "C"}, show)
```

```sh
kscript changes.kscript --read . --exec git=/usr/bin/git --exec sort=/usr/bin/sort
```

| Parameter of `run` | Meaning |
| --- | --- |
| `args: list<string>` | One argument each. No shell reads them |
| `timeout: duration = 5s` | How long the program may run, from `1ms` to `15m` |
| `program` | Its name, when you granted several. A flag without `NAME=` takes the file name, without `.exe` |
| `folder` | Where it starts, below `--read`, or below `--write` or `--edit` when there is no `--read`. `""` is that folder itself. Left out: beside the program |
| `env` | Its variables. It gets no others |
| `keep` | Names of variables that it gets from yours. Each needs `--read-env NAME`, and the script never sees the value. One that is not set is left out |
| `input` | Text for its standard input. Together with `env` it holds a little less than 1 MiB. Left out: nothing to read |
| `show = false` | It writes to your terminal while it runs, and `output` and `errors` are empty |

The result has `code`, `output` and `errors`. A code other than 0 is a result and no failure. A program that a signal ended has `-1`.

⚠️ Put a password in `env`, `keep` or `input`, never in `args`: other programs of the computer can read arguments.

## Time limit

```kscript fragment
let report = process.run(args: ["build"], timeout: 2m)
```

| Case | Result |
| --- | --- |
| `timeout:` passes first | `KS_PROCESS_TIMEOUT`. Raise `timeout:` |
| The request deadline or `--deadline` passes first | `KS_TIMEOUT`. A longer `timeout:` does not help |
| `timeout:` under `1ms` or over `15m` | `KS_VALUE_LIMIT` |

On the first run of a newly built program, Windows can take longer than usual to start it, probably because of an antivirus scan (not measured).

## When a call is refused

These stop the script.

| Code | Reason |
| --- | --- |
| `KS_GRANT` | No `--exec`, a folder outside the granted one or behind a link, or a name in `keep` without `--read-env`. At the start: a path that is not absolute, a link, a name given twice, more than 8 programs, or a program inside `--edit` |
| `KS_PROGRAM` | Several programs and no `program:`, or a name that was not granted |
| `KS_FILE_MISSING` | `folder` is not there |
| `KS_ARGUMENT` | A variable of the system's loader (`LD_`, `DYLD_`, `__XPC_`, `GCONV_PATH`) or of KScript (`KSCRIPT_`), a name twice, or a zero character |
| `KS_VALUE_LIMIT` | More than 64 arguments or 16 KiB of them, more than 64 variables or 16 KiB of them, `input` and `env` of 1 MiB together, more than 1 MiB from one stream, or a ninth program at once |
| `KS_UTF8` | The program printed something that is not UTF-8 text |

## Start a program and go on

```kscript
import "kscript/process" as process

let server = process.start(args: ["--port", "8080"])
echo "started"
let done = server->stop()
echo done.output
```

`start` takes the parameters of `run` without `timeout` and `show`, and needs the same `--exec`.

| Method | Does |
| --- | --- |
| `->wait(timeout: 5s)` | Waits for the end and gives the result of `run`. `KS_PROCESS_TIMEOUT` when it is still running: it runs on, and `catch Timeout` takes the failure |
| `->stop()` | Ends it and what it started, at once. The code is 130 |
| `->kill()` | Ends it at once. The code is 130 |

- At most 8 programs run at once.
- After `wait`, `stop` or `kill` has given a result, another call on the same program is `KS_ARGUMENT`.
- A program that is still running ends with the run.
- `start` works in `kscript run` without `--listen` and in tests. A built program, and one that runs with `--listen`, get `KS_START`.

## What a grant means

⚠️ A granted program can do whatever its arguments, variables and folder make it do, with your own rights: KScript does not hold it to `--read` or `--edit`. Grant only a program that is safe for every call that the script can make. A shell, an interpreter or a tool with plugins can do anything.

- Keep the program and its folders where only you can change them. The host checks the path and cannot prevent that somebody swaps the file at that moment.
- With `show` the program writes to the terminal itself, control characters included. Where the terminal is not the script's own, as in the debugger, in a service or with a result as JSON, the text comes when the program has ended. The limits of 1 MiB for each stream and of UTF-8 text hold there too.
- At the time limit the host ends the program, not those that it started. Such a one can keep a place of the eight until it closes its output.
- On Windows a program gets no `SYSTEMROOT`. Some need it: `keep: ["SYSTEMROOT"]` with `--read-env SYSTEMROOT`.

Needs compiler 0.21.0 or newer. An older one rejects this package.

Check: `python3 -B tests/process_run.py /path/to/kscript`.
