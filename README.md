# KScript libraries

Optional source packages for [KScript](https://github.com/orimovo/kscript-lang). Each package declares its exports in a local manifest. The compiler, VM and host permissions live in the language repository.

| Package | Responsibility |
| --- | --- |
| [kscript/mcp](libraries/kscript-mcp/src/index.kscript) | JSON-RPC replies and read-only catalogue discovery |
| [kscript/lsp](libraries/kscript-lsp/src/index.kscript) | Editor capabilities, diagnostic messages and completion replies |

The developer CLI bundles a reviewed snapshot of these services. It supplies bounded transport and compiler data. Opening a project cannot replace the built-in services. To change a service, update its source here first, run the protocol tests with the candidate CLI and update the pinned copy in the toolchain.
