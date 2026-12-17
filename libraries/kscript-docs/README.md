# kscript/docs

Renders the offline guide, the reference and the installed library pages behind `kscript docs`. The developer CLI calls it. Applications do not import it.

| Command | Result |
| --- | --- |
| `kscript docs [--port N]` | Serve on `127.0.0.1`, port 4180 by default |
| `kscript docs --export DIR` | Static copy in a new or empty directory |
| `kscript docs --quickstart` | Compact guide and installed libraries on standard output |
| `kscript docs --print [NAME]` | One chapter or `kscript/NAME` as text |
| `kscript docs --reference` | The reference data as JSON |
| `--config FILE`, `--published`, `--hide LIST`, `--versions URL`, `--stylesheet URL` | Site options. The CLI validates them |

## Contract

The CLI compiles this package and its `kscript/html` dependency from the installed catalogue. It passes data only. Nothing here is generated from this repository: the CLI supplies the chapters and reference from its own source, so they cannot drift.

| Export | Input | Output |
| --- | --- | --- |
| `routes(site)` | `site` below | `[{path, chapter}]`. `chapter` is a known slug or empty |
| `page(site, path, text)` | `text` is that chapter's Markdown | The page body. The CLI picks the content type from the path |

`site` holds `version`, `catalogue` (signed tag or null), `libraries`, `chapters` (slug, group, label, source, title and headings), `reference` (language, errors, environment, settings, commands and flags), `options` and `hidden`. Each library is the output of `kscript describe kscript/NAME`: exported functions, types and constants with doc comments, fenced examples, a reserved `deprecated` field and the host grants the code can reach.

## Reference pages

Method pages list one signature entry per method (`text->upper(): string`), as the guide's method chapters do, and every reference page with sections has an "On this page" list. There is no XML format tab: KScript has no XML dialect.

## Code colours

The CLI tokenizes `kscript` blocks with the editor's TextMate grammar and passes the runs as `site.highlight`. This library only maps scopes to the site's `hl-*` classes, so pages are coloured with no script. `export fn grammar()` holds that grammar. `generate.py` copies it from [kscript-ide](../kscript-ide/vscode/syntaxes/kscript.tmLanguage.json), which `kscript-ide/generate.py` builds from `kscript describe`. `generate.py --check` fails when the copy is stale. A library without `grammar` shows plain code.

## Security

- Chapter text, doc comments and examples are untrusted. Every character is HTML-escaped.
- A link becomes an `href` only for a fragment, a local path or an HTTPS URL with a plain host. Other links stay text. A library's relative links are dropped.
- Pages load one same-origin script. Search results are built with text nodes.
- The CLI rejects routes outside lowercase origin paths, unknown chapters, output, host calls and imports beyond declared catalogue dependencies. It fixes headers, including a strict content security policy, and bounds requests and output.

Check with `python3 -B tests/docs.py /path/to/kscript` from the repository root.
