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
| `lock(key, ttl, wait)` | A lease, or null while busy. ttl up to 60s, wait up to 2s |
| `lease->unlock()`, `->extend(ttl)` | False if the lease had ended |
| `lease->save(key, value, ttl)` | Writes only while the lease still holds |
| `take(key, limit, per, cost)` | Counts and answers in one step: `allowed`, `remaining`, `resetAfter` |
| `peek(key, limit, per)` | The same without counting |
| `reset(key)` | Clears a key's counts |

- Values are a cache and can be evicted. Do not keep the only copy of a record here.
- `put` and `forget` ignore locks. Only `save` is refused after a lease ends.
- A handler that fails with a step limit or timeout skips `finally`, so a lock frees only when its lease expires. Keep `ttl` short and write with `save`.
- A limit window starts at the first hit. Refused calls are not counted.
- `ttl` for values and `per` for limits are at most 7 days.
- With several workers, call these only while handling a request.
