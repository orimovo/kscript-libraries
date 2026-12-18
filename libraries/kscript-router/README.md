# kscript/router

Match an HTTP method and path to a handler name and named parameters in pure KScript. The package has no dependencies or host permissions. The application decides how to handle the result.

```kscript
import "kscript/router" as router

let books = router.group("/books", [
    router.get("/:id", "show"),
    router.get("/new", "form"),
    router.post("/", "create")
])
let routes: router.Router = router.table(books)
let result: router.Match = router.match(routes, method: router.Method.GET, path: "/books/007")
if not result->matched() => throw Missing "Book route did not match"
let id = result->parameter("id") ?? throw Missing "Book identifier required"
```

Copy this directory into an application as `kscript-router` and add `"kscript/router": {"path": "kscript-router"}` under `dependencies` in its `kscript.json`. Save the example as `main.kscript`, run `kscript lock main.kscript`, review the lock and run `kscript run main.kscript --locked`.

## Define routes

- `router.route(method, path, name)` creates a `Route`. The name identifies a handler in your application. No code runs during a match.
- `router.group(prefix, routes)` returns a new list with a common path prefix. A child at `/` maps to the prefix itself. Groups can nest and prefixes may contain parameters.
- `router.table(routes)` validates up to 256 declarations and returns a reusable `Router`. Pass it unchanged to `match`. Invalid declarations throw `RouteContract`, including equivalent patterns for the same method such as `/:x` and `/:y`.

Declare GET, HEAD, POST, PUT, PATCH, DELETE and OPTIONS explicitly. Write a parameter as a whole segment starting with `:`. A final `:name*` segment captures zero or more segments joined by `/`, or `""`. Every other parameter captures exactly one segment and must have a unique name within its path. Parameter and handler names use ASCII letters, digits and underscores, start with a letter or underscore, and contain up to 64 characters.

## Match a request

Call `router.match(routes, method, path)` with a path beginning with `/`. With [kscript/http](../kscript-http/README.md), pass `req.method` and `req.path` after checking `req.status == 200`. Both method and path are case-sensitive.

Matching compares complete paths. At the first position where two matching patterns differ, a literal wins over a parameter, which wins over `:name*`, regardless of declaration order. The router then checks the method. For example, a POST to `/books/new` returns 405 if GET owns that literal path, even with a POST route for `/books/:id`.

| `Match.status` | Meaning |
| --- | --- |
| 200 | `name` identifies the handler and `params` maps parameter names to strings. |
| 400 | The path or method falls outside the supported input syntax. |
| 404 | No path matched. |
| 405 | The winning path has no matching method. Pass `allow` to `http.respond` for the Allow header in declaration order. |

Failures return an empty `name` and `params`. Only 405 sets a nonempty `allow`. Request methods accept 1–32 ASCII letters, digits or hyphens. Paths accept up to 2,048 characters and 32 segments. Literal segments use ASCII letters, digits and `-._~`. Empty segments, trailing slashes except at the root, `.`, `..`, percent escapes, query strings and fragments are rejected. The router performs a linear scan without decoding or normalizing paths. To match decoded segments, split them with `pathSegments` from [kscript/query](../kscript-query/README.md) and call `router.matchSegments(routes, method, parts)`, which answers 400 for an empty, `.` or `..` segment or one containing `/`. Treat all captured values as untrusted input.

## Verify

Run these checks from the repository root with a test-enabled CLI, Rust and a native linker.

```sh
kscript test libraries/kscript-router
python3 -B tests/router.py /path/to/kscript
```

## Route helpers

Use `router.get(path, name)` and `router.post(path, name)` for common routes. A match exposes `matched()` and `parameter(name)`, which returns null for a missing parameter. The standalone package exposes `router.Method` and the four results `router.ok`, `router.badRequest`, `router.notFound` and `router.methodNotAllowed` without requiring a server adapter.
