# kscript/rooms

Rooms of WebSockets, and values that stay with one socket. Both live in [kscript/shared](../kscript-shared/README.md), so they work across several servers. Sockets come from [kscript/socket](../kscript-socket/README.md).

```kscript
import "kscript/socket" as socket
import "kscript/rooms" as rooms

fn mayJoin(user: string, room: string): bool => room == "lobby" or room == "user-{user}"

let event = rooms.receive()
if event.kind == "http" {
    let request = socket.upgrade(event)
    if request == null {
        socket.refuse(404)
    } else {
        let params = socket.route(request, "/rooms/:room/:user")
        // A real app takes the user from the sign-in, not from the address.
        if params == null or not mayJoin(params.user, params.room) {
            socket.refuse(403)
        } else {
            let id = socket.accept(maxMessage: 4096, origins: ["https://app.example"])
            if id != null {
                rooms.join(params.room, id, params.user)
                rooms.keep(id, params.room)
            }
        }
    }
} else if event.kind == "message" {
    let room = rooms.kept(event.socket)
    if room != null { rooms.send(room, event.data) }
}
```

`kscript.json` grants `"listen": true` to `kscript/socket`, `"service": true` to `kscript/shared`, and both to `kscript/rooms`. Run with `kscript serve main.kscript --service PATH --locked`.

A room name that a visitor sends gives no right by itself. Check that this visitor may join, as `mayJoin` does, and check again before a `send` or `members` of a room that the visitor names.

⚠️ Also limit how many rooms one socket may join. Each room takes space in the shared store, and a full store drops values, also those of other rooms.

| Call | Does |
| --- | --- |
| `receive()` | ⚠️ Use it instead of `socket.receive()`, or the socket is dropped: nothing else renews it. Its `rooms` events need nothing from you |
| `join(room, id, name)` | Puts the socket in the room under a name. `false` when it is gone or closing, so check the answer |
| `leave(room, id)` | `true` when it was in the room |
| `send(room, text)` | To everyone in the room, also the sender. Returns how many it reached or waits for |
| `members(room)` | The names, each once |
| `keep(id, text)` | A text of up to 1,000,000 bytes for this socket's later events. `false`, and nothing kept, when the socket is gone or closing |
| `kept(id)` | That text, or `null` |

| What | How it behaves |
| --- | --- |
| Another server | Its members get a text within 2 seconds. A text waits 10 seconds at most: up to 100 texts and 1,000,000 bytes for one socket, 4 MiB for one room in 10 seconds. What does not fit is not counted by `send`. A socket that does not collect a waiting text in time is closed with 4012 |
| A closed socket | Leaves its rooms. `kept` still answers in the `close` event, and for 10 seconds |
| A server that dies | `members` no longer names its members after a minute, and its values go. The next `send` takes them out of the room |
| A member that stops renewing | As in a program that waits with `socket.receive()`: after a minute it is in no room. A `send` or `members` between then and 10 seconds after it joined logs the room and name, once a minute for each room |
| A store too small or full | `join` and `send` throw `RoomsError`, naming `shared.maxBytes` and `shared.maxEntries`, when the store does not take a value |
| Something the store drops | A socket whose record, member list, kept value or waiting text is gone is closed with code 4012 at its next beat, and logged. Connect again and join again |
| Limits | A room name 200 characters, a member name 128, a text 65,536. A room is one value of the store: 10,000 members and 1,000,000 bytes at most, whichever comes first |
| Timers | `join` and `keep` use one of the socket's 4, under the key `kscript.rooms` |
| Errors | `RoomsError`, also when another server holds a room for more than 2 seconds |

`join` and `keep` work on sockets of the server that runs them. `send` and `members` work anywhere, such as in a job.

Keys of `kscript/shared` that start `kscript.rooms.` belong to this package. Never build a key from a visitor's text without a prefix of your own, or the visitor could write them.

Checked by `python3 -B tests/rooms.py /path/to/kscript /path/to/kscript-services`.
