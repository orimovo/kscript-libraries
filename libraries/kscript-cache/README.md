# kscript/cache

Keep a bounded snapshot of text values with expiry and tag invalidation. Copy this folder into a project and add `"kscript/cache": {"path": "kscript-cache"}` under `dependencies` in `kscript.json`.

```kscript
import "kscript/cache" as cache

let now = 1000
let notes = cache.memory()->put("notes:7", "First", now, 5s, ["notes", "user-7"])
echo notes->lookup("notes:7", 5999) // "First"
echo notes->lookup("notes:7", 6000) // null
let edited = notes->invalidate("user-7")
echo edited->lookup("notes:7", now) // null
```

Save as `main.kscript`, run `kscript lock main.kscript` and `kscript run main.kscript --locked`. No clock or host grants are required. Supply a trusted, nondecreasing millisecond time in the range 0–253402300799999. The example uses a fixed time for repeatability.

* `memory(capacity)` starts an independent store with 128 entries by default (1–256). Scope each store to the correct application and user. Keep the returned snapshot after each update. Existing references still contain the previous data.
* `put(key, value, now, ttl, tags)` replaces the value, expiry and tags. Keys contain 1–256 characters. Supply a positive duration up to 365 days. On a new key at capacity the soonest expiry is evicted, and of entries that expire together the one put first. The work of `put` grows with the logarithm of the entries, not with their number. The store it returns is a copy, so a loop of `put` copies the store for each key: add many with `putAll`.
* `putAll(values, now, ttl, tags)` adds every key and value of a map as one `put` after the other would, and copies the store once for the whole call.
* `lookup(key, now)` returns null on a miss, including the expiry instant. An empty string is a hit. `remember` takes the same arguments as `put` and preserves the original value, tags and expiry on a hit. Its fallback value is evaluated by the caller, so check `lookup` before expensive work.
* `forget(key)` removes one key. `invalidate(tag)` removes all entries with that exact tag. Supply up to 16 tags of 1–64 characters each. `purge(now)` drops expired values. Use a fresh store to clear a scope.
* Snapshots live only as long as the calling program retains them. They do not supply cross-request storage, synchronization, distributed locks or atomic rate limits.

Run `kscript test libraries/kscript-cache` and `python3 -B tests/portable.py /path/to/kscript` from the repository root.
