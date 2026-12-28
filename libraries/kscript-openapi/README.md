# kscript/openapi

Use one list of typed operations to dispatch requests, list routes, export OpenAPI 3.0.3 JSON and prepare requests for a client. This package runs without host grants.

Copy `kscript-openapi`, [kscript-router](../kscript-router/README.md), [kscript-json](../kscript-json/README.md) and [kscript-http](../kscript-http/README.md) into your project and declare the dependencies in `kscript.json`.

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/openapi": {"path": "kscript-openapi"},
    "kscript/json": {"path": "kscript-json"},
    "kscript/router": {"path": "kscript-router"},
    "kscript/http": {"path": "kscript-http"}
  }
}
```

Save this as `main.kscript`. Run `kscript lock main.kscript`, review the lock and run `kscript run main.kscript --locked`. The document is in `result.output`. A standalone build prints the JSON directly.

```kscript
import "kscript/openapi" as api
import "kscript/router" as router
import "kscript/http" as http

let operations = [
    api.operation(router.get("/notes/:id", "show"), "Read a note"),
    api.operation(router.post("/notes/:id", "save"), "Save a note", http.created)
]
let routes: router.Router = api.table(operations)
let save: api.Request = api.request(operations, "save", {id: "007"}, "Tea")
if router.match(routes, save.method, save.path).name != "save" => throw Contract "Unexpected save route"
echo api.document(operations, "Notes", "1.0")
```

## Inspect a contract

* `api.listing(operations)` returns lines like `GET /notes/:id show` in declaration order. `api.routesJson(operations)` returns a JSON array with method, path, name, summary and numeric success status.
* `api.document(operations, title, version)` groups methods under a single path such as `/notes/{id}`. Each capture is a required string path parameter. A `:name*` capture appears as `{name}` with a description, as OpenAPI has no multi-segment parameter; `api.request` takes its value with `/` separators. Responses carry plain text except for HEAD or 204. POST, PUT and PATCH accept an optional plain-text body. The application supplies handlers that implement the contract.
* `api.operation(route, summary, status)` adds an optional summary of up to 512 characters and one success status (200 by default, 201, 202 or 204). Titles and versions must contain non-whitespace and fit in 256 and 64 characters respectively. JSON strings preserve quotes, backslashes, control characters and Unicode.
* Each export checks [router limits](../kscript-router/README.md), unique operation names and consistent parameter names across methods. Invalid declarations fail before use. Large documents must fit the runtime string limit of 1 MiB.

## Call a route

`api.request(operations, name, params, body)` takes an exact map of string segments and an optional body. A missing operation, invalid parameter, unexpected body or value that would select a more specific route throws `ApiContract`. The application chooses the origin and grants network access separately. Use a trusted origin without a path or trailing slash.

With [kscript/client](../kscript-client/README.md) imported as `client`, pass the prepared request to the provider and verify its expected status.

```kscript
let reply: client.Response = client.request(save.method, origin + save.path, save.body, save.headers)
if not reply.ok or reply.status != save.status => throw Save "Unexpected save response"
```

The [loopback client](../../tests/openapi-client.test.kscript) and [server](../../tests/openapi-server.test.kscript) share a [contract](../../tests/openapi-contract.kscript). Run `python3 -B tests/openapi.py /path/to/kscript /path/to/kscript-services` at the repository root to verify the example, exports, error cases, grants and both programs on the locked VM and standalone runtime.

## From the routes

`openapi.fromRoutes(routes.table(), "Shop", "1.0")` writes the document from the routes blocks, with the types of each handler. Serve it from a route. `->meta({summary: "One book"})` names an operation and `->meta({hidden: true})` leaves one out.

`openapi.page(routes.table(), "Shop")` is a page to read the same: `get("/_api") { return routes.html(openapi.page(routes.table(), "Shop")) }`. Guard it, or leave it out of a public site.

⚠️ The document and the page list every route, also guarded ones with their types, unless a route has `->meta({hidden: true})`.

