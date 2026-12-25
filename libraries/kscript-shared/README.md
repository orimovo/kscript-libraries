# KScript shared state

A cache, locks and rate limits that every server worker sees. It needs the [KScript service](../../services/README.md#share-state-between-workers) with a `shared` store, and `"service": true` on this dependency.

```kscript
import "kscript/shared" as shared

let address = "192.0.2.1"
let limit = shared.take("login:{address}", limit: 30, per: 1m)
if not limit.allowed { echo "Wait {limit.resetAfter} seconds" }

let page = shared.get("page") ?? shared.add("page", "rendered", ttl: 1h)

let held = shared.lock("order:42", ttl: 5s, wait: 1s)
if held != null {
    held->save("order:42:summary", "rendered", ttl: 6h)
    held->unlock()
}
```

| Call | Result |
| --- | --- |
| `get(key)` | The value, or null |
| `put(key, value, ttl)` | Stores and returns the value |
| `add(key, value, ttl)` | Stores only if absent; returns the value the key holds |
| `forget(key)` | True if a value was removed |
| `timeLeft(key)` | How long the value still lasts, or null |
| `lock(key, ttl, wait)` | A lease, or null while busy. ttl up to 1d, wait up to 1h |
| `lease->unlock()`, `->extend(ttl)` | False if the lease had ended |
| `lease->save(key, value, ttl)` | Writes only while the lease still holds |
| `free(key)` | Ends a lease whose holder died. True if there was one |
| `take(key, limit, per, cost)` | Counts and answers in one step: `allowed`, `remaining`, `resetAfter` |
| `peek(key, limit, per)` | The same without counting |
| `reset(key)` | Clears a key's counts |

## Run long work under a lock

Leases over 60s, `free` and `timeLeft` need `kscript-services` 0.1.0-rc.33.

```kscript fragment
let held = shared.lock("report", ttl: 10m, wait: 30s)
if held != null {
    try { buildReport() } finally { held->unlock() }
}
```

`wait` waits for the other holder, up to an hour. A request still ends at its own deadline. ⚠️ The lease stays until `ttl` when the program is killed: `shared.free("report")` ends it by hand. For work of unknown length take a short `ttl` and call `held->extend` between the steps: it answers false when the lease has ended.

## Rules

- Values are a cache and can be evicted. Do not keep the only copy of a record here.
- `put` and `forget` ignore locks. Only `save` is refused after a lease ends.
- A handler that fails with a step limit or timeout skips `finally`, so a lock frees only when its lease expires. Keep `ttl` short and write with `save`.
- A limit window starts at the first hit. Refused calls are not counted.
- `ttl` for values and `per` for limits are at most 7 days.
- With several workers, call these only while handling a request.
