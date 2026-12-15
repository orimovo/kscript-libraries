# KScript for VS Code

Open a `.kscript` file in a trusted workspace using the KScript developer installation. The command `kscript ide install` installs the prebuilt VSIX. No npm setup or extension build is required. The editor uses `~/.kscript/bin/kscript` by default and `kscript.exe` on Windows. For a custom installation, set **KScript › Server: Path** (`kscript.server.path`) in your user settings to the absolute executable path and reload the window. Remote windows use the installation on their workspace host.

- **Run Script** (Ctrl+F5) saves the active file and runs it as a terminal task. Runtime errors stay in the terminal.
- **Start Debugging** (F5) launches the active file with `kscript debug --env dev`. Choose **KScript** if prompted. The generated launch configuration uses `${file}` and requires a developer CLI with debugger support.
- **Check File** saves the active file and checks its dependency graph. Errors appear in Problems. For an error in a different file, the message includes its path.
- **Format Document** formats the current buffer through the developer CLI. Review and save the result normally.

The editor uses `kscript lsp --env dev` over local standard I/O. Completion and the first diagnostic track unsaved changes. The server works on up to 64 open files with messages up to 1 MiB. It isolates each buffer, so use **Check File** to resolve imports. Only trust reviewed workspaces. An explicit production environment or a library selection excluding the formatter can prevent developer operations.

## Maintainers

From the libraries checkout, use Python 3.10 or newer to create the same VSIX that the release bundles.

```sh
python3 -B libraries/kscript-ide/build.py --output /tmp/kscript-ide.vsix
python3 -B tests/ide/check.py /absolute/path/to/kscript
```

The checks use Node 18 or newer, a developer CLI with LSP and formatting, and a Rust toolchain for the standalone test. Add `--code /path/to/VSCode/code` to run the installed extension inside a disposable VS Code profile on Linux. A headless session needs Xvfb. Add `--debug` to exercise a live debug session with a debugger-enabled CLI.

The KScript command only returns an installation request. The CLI owns the verified archive and editor process. The VS Code integration adapts the original KScript extension's code-mode language configuration, editor commands and grammar for the current compiler. The original license is included.
