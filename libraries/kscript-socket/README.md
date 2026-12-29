# Serve WebSockets

`kscript/socket` adds server WebSocket routes. The host owns each upgraded connection and runs the entry once per event, so no worker waits on an idle socket. An application that imports it needs no `listen` delegation: the listener is granted when you run it (`kscript serve` or `--listen`). A package that imports `kscript/socket` needs `"listen": true` on its own dependency, or `kscript lock main.kscript` fails with `KS_GRANT`. Rules and limits: [security](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#server-sockets).

```kscript
import "kscript/socket" as socket

let event = socket.receive()
if event.kind == "http" {
    let request = socket.upgrade(event)
    if request == null {
        // Not an upgrade: continue as plain HTTP with http.receive().
        socket.refuse(404)
    } else {
        let params = socket.route(request, "/rooms/:id")
        if params == null {
            socket.refuse(404)
        } else if request.headers->get("authorization", "") == "" {
            socket.refuse(401)
        } else {
            let id = params->get("id", "")
            socket.accept(maxMessage: 4096, origins: ["https://app.example"], name: "room-{id}")
        }
    }
} else if event.kind == "message" {
    socket.send(event.socket, "echo:{event.data}")
}
```

| Call | Result |
| --- | --- |
| `receive()` | `Event` with `kind` `http`, `message`, `close` or `timer`. `message` has `socket` and `data`. `close` has `socket`, `code` and `peer`. `timer` has `socket` and `key` |
| `upgrade(event)` | `Upgrade` with `path`, `query` and lowercase `headers`, or `null` for any other request. The host checks the headers again |
| `route(request, "/rooms/:id")` | Parameters, or `null` |
| `accept(..., idle: 0)` | The socket handle, or the host's status sent over HTTP (400 headers, 403 origin, 409 name, 503 full) and `null` |
| `refuse(status)` | Any status from 400 to 599 instead of upgrading |
| `timer(socket, key, after)`, `repeat(socket, key, every, after = 0)` | One-shot or repeating timer by key. Delay 100 ms to 24 h, key 1 to 128 of letters, digits and `. _ : - /`, at most 4 per socket. A bad key or delay returns `false` and sets nothing. Setting a key again replaces it |
| `cancelTimer(socket, key)` | `true` when a timer or its waiting event was stopped |
| `idle(socket, ms)` | Close with 1008 after `ms` of silence from now. Only shortens the host limit (300 s) |
| `send`, `sendTo` | Text to one handle or one claimed name. `false` when it is gone |
| `close`, `closeTo`, `closeAll` | Close by handle, name or label with 1000, 1008, 1009 or 4000–4999, and a `reason` of at most 123 bytes |

`upgrade` joins repeated `Connection`, `Cookie` and `X-Forwarded-For` lines in order. Any other repeated header (such as `Authorization`) returns `null`, so one value is never picked. More than 62 header lines also return `null`, and header values are trimmed of space and tab only, as the host does. ⚠️ `headers` are as the browser sent them. Where `http.sessionCookie` of kscript.json names the sign-in cookie, it has that name here, and `kscript/auth` finds nobody signed in from them. `accept` answers 400 for a name or label the host would refuse (1 to 128 of `A-Za-z0-9._:-/`) and 500 for `maxMessage` outside 1 to 1 MiB or `idle` outside 100 to 3600000 ms (an `idle` above the operator's limit, 300 s by default, still ends the event). A fifth timer key, an `idle` above the host limit or a closed socket is the host's to refuse and ends that event. In `kscript test`, `test.socket` of `kscript/test` talks to the routes of a site that `test.server` started.

A request with an `Origin` header is refused unless `origins` lists it exactly. A name has one socket at a time (`replace: true` closes the old one with 1008). A label can only be closed by. Messages are text only, at most `maxMessage` bytes (1 MiB ceiling). The socket count, the send queue and a slow reader are bounded by the host. There is no broadcast: close sockets yourself when you revoke a credential, because authority is checked at upgrade only.
