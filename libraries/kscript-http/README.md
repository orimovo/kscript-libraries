# Serve a KScript page over loopback

The [example](../web.kscript) reads `name.txt` only for `GET /`. It passes that name to the [home page](../_components/home.kscript) and [hello card](../_components/hello-card.kscript). The card renders the name as [escaped text](../kscript-html/README.md). All markup is ready when the browser receives the response.

Use a matching KScript CLI with host support. From the repository root, run the following in a POSIX shell.

```sh
cd libraries
data=$(mktemp -d)
printf '%s' 'Jo & <friends>' > "$data/name.txt"
kscript check web.kscript --locked
kscript run web.kscript --read "$data" --listen 127.0.0.1:8080 --locked
```

Run `curl -i http://127.0.0.1:8080/` in another terminal within five seconds. Look for `<h1>Hello, Jo &amp; &lt;friends&gt;!</h1>` in the response. To choose an available port, pass `--listen 127.0.0.1:0` and use the address printed to stderr.

For a standalone executable, run the following from the same directory with the Rust compiler and native linker available.

```sh
kscript build web.kscript --out ./web --locked
./web --read "$data" --listen 127.0.0.1:8080
```

Use `web.exe` for the Windows output. To run the complete test with an automatic loopback client, invoke `python3 -B tests/web.py /path/to/kscript` from the repository root.

## Handle requests

Change `serve(1)` to `serve(3)` in the example to handle three successive connections on the same listener. Each call to `http.receive()` waits for one request. Call `http.send(status, html)` once before receiving another request.

| Request | Result |
| --- | --- |
| HTTP/1.1 GET with a supported path and Host header | `{status: 200, path: "/..."}`. The example maps unknown paths to 404. |
| Unsupported method | 405 with `Allow: GET` |
| Malformed request head, missing or duplicate Host, body framing | 400 |

This example accepts simple paths containing ASCII letters, digits, slashes, hyphens, dots, underscores and tildes. It supports a single hostname or IPv4 address with an optional port. Request bodies, query strings, persistent connections and TLS are outside the example. Each response ends when the connection closes. Supply only trusted rendered HTML to `send`. Error responses have fixed bodies.

The host limits the header frame to 64 KiB. Accepting a connection and reading its headers share a five-second deadline. An incomplete frame, invalid UTF-8, timeout or missing grant stops the program. Use this for local development and testing.
