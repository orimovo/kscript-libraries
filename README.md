# KScript libraries

Optional source packages for [KScript](https://github.com/orimovo/kscript-lang). Each package declares its exports in a local manifest. The compiler, VM and host permissions live in the language repository.

| Package | Responsibility |
| --- | --- |
| [kscript/mcp](libraries/kscript-mcp/src/index.kscript) | JSON-RPC replies and read-only catalogue discovery |
| [kscript/lsp](libraries/kscript-lsp/src/index.kscript) | Editor capabilities, diagnostic messages and completion replies |

The developer CLI bundles a reviewed snapshot of these services. It supplies bounded transport and compiler data. Opening a project cannot replace the built-in services. To change a service, update its source here first, run the protocol tests with the candidate CLI and update the pinned copy in the toolchain.

## Run a server-rendered page

Follow the [HTTP example and limits](libraries/kscript-http/README.md) with the developer CLI. The [application](libraries/web.kscript) imports [file I/O](libraries/kscript-io/README.md) and [HTTP](libraries/kscript-http/README.md). Its [components](libraries/_components/home.kscript) call the [HTML renderer](libraries/kscript-html/README.md) in KScript. The page needs no JavaScript, YAML or separate template engine.

````kscript
import "kscript/html" as html

export fn render(name: string): string {
    let card = ```html
<article class="hello-card">
  <h1>Hello, {name}!</h1>
</article>
```
    return html.render(card, {name: name})
}
````

The template is trusted markup. The renderer accepts slots in text positions and escapes values once. A name containing `{name}` stays literal. An application imports components explicitly, which lets the compiler check their signatures and the resolver lock their dependencies.

## XML data

[kscript/xml](libraries/kscript-xml/README.md) reads and writes small XML documents as plain data. It has no filesystem or network permissions. The caller chooses how to obtain and store the text.

```kscript
import "kscript/xml" as xml

let book = xml.read('<book id="7">Tea &amp; coffee</book>')
assert(book.attributes.id == "7")
echo xml.write(book)
```

## Verify a change

The [workflow](.github/workflows/libraries.yml) pins the language host, checks the candidate MCP and LSP packages with real client transcripts, then runs the package tests on both the VM and standalone programs. The native tests require a Rust toolchain on the test machine. For the web tests use a KScript CLI with host support and allow a temporary loopback listener.

```sh
python3 -B tests/web.py /absolute/path/to/kscript
python3 -B tests/xml.py /absolute/path/to/kscript
```

## Plan development and deployment

The [provider library](libraries/kscript-providers/README.md) builds structured argument lists for local runs and digest-pinned Docker jobs. It has no shell or Docker access. [The example](examples/providers/plans.kscript) keeps the planner out of production. [Tests](tests/providers.py) run both KScript backends, including the worker build, without contacting a registry or deploying a container.

## LaTeX docblocks

Import [kscript/latex](libraries/kscript-latex/README.md) as `latex` to validate the supported subset of TeX syntax in matching fenced blocks. The [example](examples/latex/main.kscript) returns the original text including backslashes. It does not run TeX or make a document safe for external processing. Use the KScript compiler at `f9a24cb` or later.

## Editor, debugger and tests

Install [kscript/ide](libraries/kscript-ide/README.md) with `kscript lib add kscript/ide` followed by `kscript ide install`. The prebuilt extension connects to the language server and [debugger](libraries/kscript-debug/README.md). F5 can stop at breakpoints and inspect locals in the VM. The debugger does not grant scripts access to host services.

Add [kscript/test](libraries/kscript-test/README.md) to an application with `kscript lib add kscript/test`. Use `kscript test` for recursive discovery or `kscript test path/to/math.test.kscript` to run a single file. Each named case runs with fresh VM state.
