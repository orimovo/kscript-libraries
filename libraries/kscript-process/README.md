# Run one trusted executable

Use a CLI with host support. Declare a local `kscript/process` dependency in your application's `kscript.json`. Only the application entry module can call this adapter.

```json
{"schemaVersion":1,"dependencies":{"kscript/process":{"path":"kscript-process"}}}
```

Place the reviewed package in `kscript-process/` beside this manifest and save the following as `main.kscript`.

```kscript
import "kscript/process" as process

let result: process.Result = process.run(args: ["--version"])
if result.code != 0 => throw Process "Version command failed"
echo result.output
```

Choose a trusted tool that accepts `--version`. Pass the absolute path at runtime for either the VM or a compiled application.

```sh
kscript lock main.kscript
kscript run main.kscript --exec /opt/tools/report --locked
kscript build main.kscript --out app --locked
./app --exec /opt/tools/report
```

## Arguments and results

`run(args: list<string>, timeout: duration = 5s): Result` passes each string as one argument without shell expansion. Pass `[]` for no arguments. The child starts in the executable's directory with a cleared environment and null stdin.

- `code` is the integer exit code. A nonzero exit returns a result. Signal termination without an exit code gives `-1`.
- `output` and `errors` contain stdout and stderr respectively. Both must be UTF-8. The host preserves line endings.
- The host accepts up to 64 arguments and 16 KiB of UTF-8 across all arguments. Embedded NUL is invalid. Each output stream is limited to 1 MiB. Excess data fails with `KS_VALUE_LIMIT` and invalid UTF-8 fails with `KS_UTF8`.

## Time limit

A program gets five seconds. Set `timeout:` to give it longer or less.

```kscript fragment
let report = process.run(args: ["build"], timeout: 2m)
```

| Case | Result |
| --- | --- |
| `timeout:` passes first | `KS_PROCESS_TIMEOUT`. Raise `timeout:` |
| The request deadline or `--deadline` passes first | `KS_TIMEOUT`. A longer `timeout:` does not help |
| `timeout:` under `1ms` or over `15m` | `KS_VALUE_LIMIT` |

On the first run of a newly built program, Windows can take longer than usual to start it, probably because of an antivirus scan (not measured). Set a longer `timeout:` if that matters.

Needs a compiler newer than 0.13.0. An older one rejects this package.

## Grant boundary

`--exec` grants one absolute executable path. Missing, repeated, relative and symbolic-link grants fail with `KS_GRANT`. Use an `.exe` on Windows. Keep the executable and all its directories trusted and stationary. The host checks paths and cannot prevent concurrent replacement.

The script controls every argument. Grant only a program safe for every argument the application may pass. A shell, interpreter or tool that accepts commands, loads plugins or writes arbitrary files can confer the operating system privileges of the caller. The child runs outside KScript's file and network permission checks. Use OS isolation for untrusted workloads.

Process creation uses a synchronous OS call. On timeout the host attempts to kill the direct child. Descendants can outlive the child. A descendant retaining a pipe can keep a reader occupied until it closes the pipe. Across requests, at most eight operations can be outstanding, including readers and cleanup. Additional calls fail with `KS_VALUE_LIMIT`.
