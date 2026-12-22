# Use Redis string keys and counters

Run `kscript lib add kscript/redis` in a KScript application with the matching developer CLI with host support. This package is self-contained. Save the following as `main.kscript` and use a disposable local Redis database for the example.

```kscript
import "kscript/redis" as redis

if not redis.ping() => throw ExampleError "Unexpected PING reply"
let key = "demo:greeting"
if not redis.set(key, "Hello, José!\r\n", ttlSeconds: 60) => throw ExampleError "Unable to store greeting"
if redis.get(key) != "Hello, José!\r\n" => throw ExampleError "Unexpected greeting"
if not redis.delete(key) => throw ExampleError "Unable to remove greeting"
if redis.get(key) != null => throw ExampleError "Greeting still present"
```

```sh
kscript lock main.kscript
kscript run main.kscript --connect 127.0.0.1:6379 --locked
kscript build main.kscript --out ./demo --locked
./demo --connect 127.0.0.1:6379
```

| Function | Result |
| --- | --- |
| `ping()` | Returns true on PONG. |
| `get(key)` | Returns the stored string, including an empty string, or null for a missing key. |
| `set(key, value, ttlSeconds: 0)` | Replaces the value and returns true. Zero or omitted TTL removes any previous expiry. A positive TTL sets expiry in seconds with the same SET command. |
| `exists(key)` | Returns true if the key exists. |
| `delete(key)` | Returns true if the key was removed. |
| `expire(key, seconds)` | Sets a positive expiry and returns false for a missing key. |
| `increment(key)` | Uses INCR and returns the new signed integer. A missing key becomes 1. |

`ping`, `get` and `exists` may be entries of a [`parallel` block](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#parallel-blocks). The others can write, so they are refused there (`KS_PARALLEL`).

```kscript
import "kscript/redis" as redis

let page = parallel {
    title: redis.get("page:title"),
    draft: redis.exists("page:draft")
}
echo page.title ?? "Untitled"
```

⚠️ Version 0.1.3 needs a KScript release after 0.13.0. An older compiler refuses the package (`KS_CALL`), and a whole library catalogue that holds it (`KS_CATALOG_INCOMPATIBLE`).

## Protocol and limits

Keys and values are UTF-8 text. RESP2 bulk strings use byte lengths so embedded line breaks stay inside a single argument. Each operation opens a fresh TCP connection and sends one command followed by QUIT. The adapter reads through EOF and checks both replies, including the byte count of a returned value. Redis errors and malformed replies stop the script. Only a valid null bulk reply denotes a missing key. A failed or timed-out write may have succeeded on the server. Take care before repeating an increment.

Only the entry script can call the reviewed adapter. Supply the [same explicit endpoint grant as TCP](../kscript-net/README.md#grant-one-destination) at runtime. The grant covers the entire endpoint, including raw TCP if the application also imports the network adapter. Use an isolated, trusted Redis endpoint. This client requires RESP2, QUIT and access to the default database without AUTH. It sends plaintext and has no TLS, cluster redirects, subscriptions or connection pooling.

The request and reply each have a 1 MiB ceiling including framing and QUIT. A five-second deadline covers each exchange or the remaining request budget in a service handler. A read past its deadline closes its connection and is not sent again. Missing grants, deadlines, invalid UTF-8 and oversized frames fail with the TCP adapter's error codes.
