# kscript/dev

The tools of development: format, assistant server, editor, debugger and tests. A bundle only lists packages. It needs a KScript after 0.18.0-rc.1.

```sh
kscript lib add kscript/dev
```

| Adds |
| --- |
| `kscript/fmt` |
| `kscript/mcp` |
| `kscript/lsp` |
| `kscript/debug` |
| `kscript/test` |
| `kscript/test-app` |
| `kscript/ide` |
| `kscript/chrome` |

It grants no rights. It is declared with the labels `dev`, `local`, `ci`. Add a right to the package that needs it by name; the reply lists them in `needs`. How bundles work: [packages](https://github.com/orimovo/kscript-lang/blob/main/docs/packages.md#bundles).
