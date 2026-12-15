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
