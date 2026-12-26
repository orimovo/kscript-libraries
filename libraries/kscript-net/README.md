# Exchange UTF-8 text over TCP

Use the KScript developer CLI with host support. Run `kscript lib add kscript/net` in your application, then save the following as `main.kscript`.

```kscript
import "kscript/net" as net

echo net.line("hello")
```

For a TCP echo service on loopback port 7000, the example prints `hello`. Use the address of your own trusted service.

```sh
kscript lock main.kscript
kscript run main.kscript --connect 127.0.0.1:7000 --locked
kscript build main.kscript --out ./client --locked
./client --connect 127.0.0.1:7000
```

## Choose the reply boundary

| Call | Behaviour |
| --- | --- |
| `net.line(message)` | Send one line with CRLF appended. Reject CR or LF in the message. Return the first line without its LF or CRLF. |
| `net.exchange(data)` | Send the exact text and read until the peer closes its write side. |
| `net.exchange(data, delimiter: "\r\n\r\n")` | Return text through the first complete delimiter, including it. Discard any following bytes. An empty delimiter selects EOF. |

Each `line` and `exchange` opens a fresh connection, sends the request, shuts down writes and reads one reply. All stages share a five-second deadline. Inside a `--serve` handler the remaining request budget applies. There are no automatic retries. A timeout can occur after the server has acted.

Requests and EOF replies each have a 1 MiB limit. Delimited replies must fit in 64 KiB including the delimiter. The delimiter may contain up to 64 UTF-8 bytes. Exceeding a limit stops execution with `KS_VALUE_LIMIT`. Missing delimiters, invalid UTF-8, timeouts and socket errors produce `KS_STREAM`, `KS_UTF8`, `KS_TIMEOUT` and `KS_IO` respectively.

## Keep one connection

⚠️ Needs a KScript newer than 0.18.0.

`net.talk(data)` keeps one connection, so the next message can depend on the answer before it. It sends the exact text and returns what comes next, up to and including a line feed.

```kscript
import "kscript/net" as net

let hello = net.talk({name: "ada"}->toJson() + "\n")->parseJson()
echo net.talk({session: hello}->toJson() + "\n")
```

| Case | Result |
| --- | --- |
| Another end of the answer | `net.talk(data, delimiter: "\r\n")` |
| Two answers at once | The second waits for the next call. `net.talk("")` reads it without sending |
| The run or request ends | The connection closes. Each request of a server has its own |
| A failure | The connection closes and the next call opens another. The codes are those of `exchange` |

## Grant one destination

Only the entry script can call the reviewed adapter. Pass one `--connect IP:PORT` at runtime. Use a nonzero port on an IPv4 loopback or RFC 1918 address, or an IPv6 loopback or unique local address such as `[::1]:7000`. Hostnames, scoped IPv6, wildcard addresses, public destinations, duplicate grants and absent grants fail with `KS_GRANT`. A listener grant gives no outbound access.

The grant permits raw TCP traffic to that service. Review the application and limit the service's privileges. Messages travel in cleartext. Use a trusted private endpoint or local TLS proxy.
