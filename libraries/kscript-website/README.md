# kscript/website

One import for a normal page. Each member is the library itself, so its types, methods and rules are the ones in its own guide.

```sh
kscript lib add kscript/website
```

The command installs the ten packages a page needs and lists them. It grants nothing. Serving a site needs one permission, which you give yourself in `kscript.json`:

```json
{ "kscript/routes": { "listen": true } }
```

Keep the `path` and `pin` the command wrote, add `"listen": true` beside them and run `kscript lib get`. Save this as `main.kscript`:

````kscript
import "kscript/website" as web

view Home(name: string) {
    ```html
    <h1>Hello, {name}!</h1>
    ```
}

fn home(request: web.http.Request): web.view.Html => Home("world")
fn health(): web.app.Response => web.routes.json('{"ok":true}')

routes {
    get("/", home)->name(home)
    get("/health", health)->name(health)
}
````

Run `kscript lock main.kscript`, then `kscript serve`.

| Member | Library | Write |
| --- | --- | --- |
| `web.html` | [kscript/html](../kscript-html/README.md) | `web.html.escape(text)` |
| `web.view` | [kscript/view](../kscript-view/README.md) | `view Page(title: string) { ... }`, `web.view.Html` |
| `web.component` | [kscript/component](../kscript-component/README.md) | `component Card { ... }` |
| `web.routes` | [kscript/routes](../kscript-routes/README.md) | `routes { ... }`, `web.routes.json(text)` |
| `web.http` | [kscript/http](../kscript-http/README.md) | `web.http.Request`, `web.http.notFound` |
| `web.app` | [kscript/web](../kscript-web/README.md) | `web.app.Context`, `web.app.Response` |

`view`, `component` and `routes` are written bare. A member that no file names is not compiled or locked. To use another library for one of them, import it with that name: `import "acme/view" as view`.

Libraries that a site often adds next, such as [kscript/middleware](../kscript-middleware/README.md) or [kscript/orm](../kscript-orm/README.md), keep their own import.
