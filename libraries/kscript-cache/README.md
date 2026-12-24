# kscript/cache

Keep a bounded snapshot of text values with expiry and tag invalidation. Copy this folder into a project and add `"kscript/cache": {"path": "kscript-cache"}` under `dependencies` in `kscript.json`.

```kscript
import "kscript/cache" as cache

let rates = cache.memory()->put("eur", "1.08", ttl: 1h, tags: ["rates"])
echo rates->lookup("eur") // "1.08"
echo rates->lookup("eur", now: datetime.now() + 1h) // null
echo rates->invalidate("rates")->lookup("eur") // null
```

Save as `main.kscript`, run `kscript lock main.kscript` and `kscript run main.kscript --locked`. No host grants are required: `now` is the present when you leave it out, and your own file reads the clock. In a test, [fix the time](https://github.com/orimovo/kscript-lang/blob/main/docs/testing.md#fix-the-time-and-the-numbers) or pass `now`.

* `memory(capacity)` starts an independent store with 128 entries by default (1–256). Scope each store to the correct application and user. Keep the returned snapshot after each update. Existing references still contain the previous data.
* `put(key, value, ttl, tags, now)` replaces the value, expiry and tags. Keys contain 1–256 characters. Supply a positive duration up to 365 days. On a new key at capacity the soonest expiry is evicted, with lexical key order breaking ties.
* `lookup(key, now)` returns null on a miss, including the expiry instant. An empty string is a hit. `remember` takes the same arguments as `put` and preserves the original value, tags and expiry on a hit. Its fallback value is evaluated by the caller, so check `lookup` before expensive work.
* `forget(key)` removes one key. `invalidate(tag)` removes all entries with that exact tag. Supply up to 16 tags of 1–64 characters each. `purge(now)` drops expired values. Use a fresh store to clear a scope.
* Snapshots live only as long as the calling program retains them. They do not supply cross-request storage, synchronization, distributed locks or atomic rate limits.

Run `kscript test libraries/kscript-cache` and `python3 -B tests/portable.py /path/to/kscript` from the repository root.
