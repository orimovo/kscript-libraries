# KScript for VS Code

Open a `.kscript` file in a trusted workspace with a KScript developer installation. Run `kscript ide install` to install the prebuilt VSIX. No npm setup or build step is required.

The extension looks for `~/.kscript/bin/kscript` (`kscript.exe` on Windows). For a custom installation, set **KScript › Server: Path** (`kscript.server.path`) in your user settings to the absolute executable path. The server restarts when the setting changes. `kscript.server.extraArgs` adds words to `kscript lsp` and `kscript.server.trace` writes the protocol messages to the **KScript Protocol** output. Both are your own settings; a workspace cannot set them. Remote windows use the installation on their workspace host.

## Getting started

- **KScript: New Script** creates a `.kscript` file with a runnable example. **New Project** runs `kscript make app` with the chosen CLI, API, full-stack or web profile in a new directory. Neither command overwrites an existing file or directory.
- **Run Script** (Ctrl+F5) saves the active file and runs it as a terminal task. Runtime errors stay in the terminal.
- **Debug Script** or **Start Debugging** (F5) launches the active file with `kscript debug --env dev`. Choose **KScript** if prompted. See [Debug a program](#debug-a-program).
- **Check File** saves the active file and checks its dependency graph. Check File and Check Project show errors in Problems, including when the CLI exits with status 1. A message about a different file includes its path.
- **Format Document** formats the current buffer through the developer CLI. Review and save the result normally.
- Text blocks tagged `html`, `css`, `sql`, `json`, `yaml`, `md`, `xml`, `js` or `ts` are formatted by the formatter your editor already has for that language. A block stays as typed without one, or when a filled-in piece such as `{id}` would change. **Format Project** leaves blocks as written.
- A task of type `kscript` in `tasks.json` runs `check`, `test`, `run` or `serve` with an optional `file`, and its mistakes are listed in Problems. The matchers are `$kscript` and `$kscript-single`. Warnings stay in the terminal, as they name no line.
- **Run Tests** discovers `*.test.kscript` files across the workspace. The Testing view lists each file and the tests in it. Run a file, a single test or **Run Tests in This File**; a failure is marked on its line. The Testing output lists individual cases, output and failures. A dirty test file is saved before execution.

- **Run Command** lists supported commands reported by the installed binary. **Run Project**, **Check Project**, **Serve Site** and **Format Project** use the selected workspace. Check the proposed edits before saving formatted files.
- **Add Import** inserts a local module or selected library with an unused alias. Type `f` at the start of a statement for snippets or use **Insert Snippet**. Only saved `.test.kscript` files offer the test declaration snippet and the compiler’s `assert()` completion. Ordinary code receives `KS_TEST_ONLY` with a suggestion to use a refined type or a descriptive error. HTML document blocks support closing tags.
- **Make** in the sidebar lists the installed CLI's generators. Open the folder containing `kscript.json`, select a generator and enter a name such as `BlogPost`. The editor opens the generated file. **KScript: Make** also works from the command palette.
- The code lens above a named test runs that case with `kscript test --filter`. Make, project discovery and filtered tests need a developer binary containing those commands. The 0.1.5 preview predates these additions.

Set `kscript.codeLens.enabled` to `false` to hide Run, Debug, test and reference actions above the code.

## Debug a program

Click in the margin for a breakpoint and press F5. A program that reads files, connects or answers web requests needs rights. List them in `.vscode/launch.json`:

```json
{
  "type": "kscript", "request": "launch", "name": "Shop",
  "program": "${workspaceFolder}/main.kscript",
  "grants": ["--read", "data", "--listen", "127.0.0.1:8000"]
}
```

A project cannot give itself a right. Before the program starts, the editor lists what it asks for, with full paths:

| Answer | Meaning |
| --- | --- |
| **Allow Once** | For this start |
| **Always for This Folder** | Until a right, the program or the folder changes. Not offered for `--exec`, `--service` and `--edit` |
| **Cancel** | Nothing starts |

**KScript: Forget Rights Given While Debugging** makes the editor ask again.

| Field | Meaning |
| --- | --- |
| `program` | A `.kscript` file of the project, or the open one |
| `args` | Words for the script's `main` |
| `stopOnEntry` | Pause at the first statement |
| `grants` | `--read`, `--write`, `--edit`, `--public`, `--read-env`, `--connect`, `--listen`, `--port`, `--serve`, `--service`, `--exec` |
| `cwd` | A folder of the project. Without it, the folder of the nearest `kscript.json` |
| `env` | Values for names that `--read-env` allows |
| `environment` | `dev` or `local` |
| `locked` | Stop when the lock differs |

`${env:NAME}` is refused: use `"grants": ["--read-env", "NAME"]`, so that you are asked.

## Exploring code

With a current developer CLI and `kscript/lsp` 0.2.0, the editor provides completion details, signature help, type and parameter hints, semantic highlighting, folding, the Outline, hover documentation and links to relative KScript imports. Use F12 to jump to a definition, **Go to Type Definition** for a type, Shift+F12 to find references and F2 to rename a symbol. The lightbulb offers eligible `let` and `var` fixes. Go to Symbol in Workspace searches open KScript buffers by default. Renaming a script within its directory updates direct relative imports in open buffers in that directory.

Open **KScript** in the activity bar to follow the caret or highlighted completion. **Search Docs** finds built-in types, properties and methods offline. Selecting a result pins the entry. Open the popup to inspect a worked example and follow links between entries. **Run** under an example runs it with no rights (no files, network, environment or programs), through `kscript mcp` in an empty folder, and shows the output there. To run code with rights, use **Open in editor**. Use the pin button to resume following the caret. The extension also offers the assistant server `kscript mcp` to agents, one for each trusted folder: as **KScript Docs** in VS Code, as `kscript` in Cursor. The CLI checks the project's tool selection first. No settings file is written.

The extension uses `kscript lsp --env dev` over local standard I/O. Click **KScript** in the status bar to see the connection log. Run **KScript: Restart Language Server** after replacing the executable. Older servers continue to provide completion and diagnostics.

### Scope

The server handles up to 64 open files and 1 MiB per message. Only trust reviewed workspaces. An explicit production environment or a library selection excluding developer tools can prevent operations.

### Navigate a project

The language server reads the folders of a trusted window, up to 8 of them (`kscript lsp --workspace FOLDER --env dev`). It never runs or writes your files.

| You want | Do this |
| --- | --- |
| Problems in closed files that an open one imports | Nothing. They are listed under their own file |
| One folder only, for this session | **KScript: Select Project for Navigation** |
| Open files only, for this session | The same command, **Open files only** |
| Open files only, always | Set `kscript.project.auto` to `false` in your user settings |

A workspace cannot set `kscript.project.auto`, and opening a document never adds a folder. Without a folder, an import of a closed file is marked as information and the rest of the file is still checked.

F12 on an import opens its module. Go to Symbol in Workspace, definitions, direct references and rename now include closed sources in the checked graphs. Unsaved buffers take precedence. F2 previews edits after rechecking the affected graphs. If you rename a script in the same directory, the editor can update checked relative imports in closed files too. Review the edits and refresh affected development locks before committing. The server never runs scripts or writes files.

The server holds up to 8 projects. In each it starts from the first 64 scripts beside `kscript.json` and from the tests, and reads up to 512 files and 4 MiB. Linked paths and conflicting declarations can block edits. F2 supports up to 1,024 occurrences within the message budget. Field and enum member renames, exported parameter labels and extension methods are excluded.

New, renamed, deleted and changed files are followed by themselves. A server older than the extension reads the project once: run **KScript: Restart Language Server** there after a change on disk.

## Maintainers

From the libraries checkout, use Python 3.10 or newer to build and test the packaged VSIX.

```sh
python3 -B tools/builds.py ide --output /tmp/kscript-ide-build
python3 -B tests/ide/check.py /absolute/path/to/kscript --editor
```

Use a fresh output directory. The pinned builder checks that two builds are byte-identical. The developer archive is capped at 128 KiB. Regenerate syntax and snippets with `python3 -B libraries/kscript-ide/generate.py /absolute/path/to/kscript`. The CLI supplies the language catalogue and executes the package’s [snippet generator](syntax/generate.kscript). The tests require Node 18 or newer, a developer CLI with LSP, testing and formatting, and a Rust toolchain for the standalone test. Add `--code /path/to/VSCode/code` for an installed-extension test in a disposable VS Code profile on Linux. A headless session needs Xvfb. Add `--debug` for a live debug session. The `--editor` suite requires a CLI with project navigation support. Omit it when testing compatibility with an older server.

The KScript command returns an installation request. The CLI owns the verified archive and editor process. The VS Code integration adapts the [original KScript extension](https://github.com/orimovo/kscript/tree/master/editors/vscode) icons, code-mode language configuration, commands and grammar for the current compiler. The original license is included.

## FlowIDE desktop

Install the KScript developer CLI. In FlowIDE 0.20.1, disable the bundled C# KScript extension (`orimovo.kscript`). Choose **Extensions → + → From a file**, import the 0.5.4 `kscript-ide.vsix` from the matching catalogue and reopen a trusted folder. The extension uses `~/.kscript/bin/kscript` by default. Set `kscript.server.path` to an absolute path for custom installs. Older 0.2.0 archives have a Check File and Format incompatibility with FlowIDE's extension host.

Use the integrated terminal to run `kscript make app demo`. Open `demo/main.kscript` and try completion, Check File and Format Document. Run `kscript main.kscript` from the demo folder. The VS Code debugger instructions above apply to VS Code.

## Write and explore code

Type `f` on a blank statement line inside a function and select **for** or **fori**. Tab moves between placeholders. Use **Insert Snippet** to browse declarations, tests and native types. **KScript: Add Import** offers local modules and selected source libraries. Choose an alias to insert an import at the start of the active file. Nothing is installed or saved automatically.

**KScript: Make** asks the developer CLI which templates it provides. Choose a template and name to create and open the file. This command and automatic `fn main()` startup require a CLI newer than preview 0.1.5. **Open Docs** displays the symbol at the caret with a searchable offline reference. Expand a heading to inspect a snippet. Pin the pane to retain the current entry.

### Edit library blocks

In a trusted workspace the server resolves the imported signatures. With a CLI supporting library blocks, request completion in a named header such as `model User(`, after a field name and colon, or after `fn ` inside the model. Accept a method to start editing its body.

For an imported library named `policy`, start `export policy SignedIn { fn al` and request completion. If the library declares `requiredAllowed(self: Policy, verified: bool): bool`, accepting the method inserts `allowed(verified: bool)` and puts the cursor in its body. An existing return annotation or body stays intact. The method runs when called. For example, another file can import the same library and the policy file as `policies`, bind `let guard = policies.SignedIn()` and call `guard->allowed(true)`.

Inside a route group, complete a child call or type `->` after a route with a named handler to see modifiers. Accepting a call puts the cursor inside its parentheses. The library supplies the available names, including when imported under a different alias.

### Colours in text blocks

Blocks tagged `html`, `sql`, `json`, `css`, `scss`, `yaml`, `md`, `xml`, `js` or `ts` take the colours of the editor's own grammar for that language. A filled-in name such as `{id}` or `{$brand}` stands out.

### Stylesheets

`.ks.css` and `.ks.scss` files open as **KScript CSS** and **KScript SCSS**, with the CSS and SCSS colours, `{$name}` slots marked, and the editor's own completion and hover. The editor's CSS error checks do not run in them. A language server that checks stylesheets lists their mistakes; otherwise `kscript css` reports them.

### Markdown code blocks

Fenced blocks tagged `kscript` in Markdown files and the Markdown preview use the KScript grammar. [The injection grammar](vscode/syntaxes/kscript.markdown.tmLanguage.json) embeds `source.kscript`, so it follows the generated grammar without a separate snapshot.

### Regenerate editor syntax

The IDE library owns [the native snippet generator](syntax/generate.kscript). From this directory run `python3 -B generate.py /path/to/kscript` with the pinned developer CLI. It executes the KScript generator and reads `kscript describe --json` for the grammar's native types. A type that only a later compiler has goes into `LATER` in `generate.py`, so the snapshot is the same with both compilers. The checked-in snapshots keep the offline build independent of the compiler build. The editor tests regenerate both in memory and reject drift. No generator runs when opening a project.
