# KScript debugger

Run `kscript debug --env dev` from a Debug Adapter Protocol client or use F5 in the KScript VS Code extension. The developer CLI also accepts `--env local`. The service reads and writes Content-Length frames over standard I/O. It opens no network listener.

Send `initialize` with one-based lines and columns, then `launch` with an absolute path to a saved script. For example, the launch arguments can be

```json
{"program":"/work/shop/main.kscript","stopOnEntry":true,"locked":true}
```

Both flags default to false. Existing development locks are checked on every launch. Use `locked` to require the lock as well. Launch checks imports with the development resolver and rejects programs requiring host I/O. Only run reviewed scripts in trusted directories.

After the `initialized` event, set line breakpoints by source path and send `configurationDone`. A breakpoint pauses before the statement executes. Inspect `threads`, `stackTrace`, `scopes` and `variables` while stopped. Resume with `continue`, `next`, `stepIn` or `stepOut`. Frame and variable references expire on resume. The adapter forwards script output at stops and exit. Runtime errors produce stderr output, exit code 3 and a termination event. Send `disconnect` to close the session.

The adapter handles one launch and one VM thread. It reads commands while configuring, stopped or finished. Running pause, expression evaluation, editing variables, conditional breakpoints, exceptions as stops and native executables are unsupported. Messages are limited to 1 MiB. A source can have up to 256 breakpoints. Each page returns up to 32 frames or 128 locals with 512-byte text previews. Treat local values and output as private.

The bundled [handler](src/index.kscript) builds replies and events from checked data. A project cannot replace it. Test the source library on both backends with `python3 -B tests/debug.py /absolute/path/to/kscript` from the libraries checkout. The compiler repository exercises live DAP requests with `cargo test --locked --features debug,host --test debug`.
