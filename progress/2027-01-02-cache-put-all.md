# `putAll` of kscript/cache

`kscript/cache` 0.1.0-rc.9. A loop of `put` copies the store once for each key, as an immutable store must. `putAll(values, now, ttl, tags)` copies it once.

| 500 new keys on a full store of 256 | Loop of `put` | `putAll` |
| --- | --- | --- |
| Steps, kscript-lang main | 181,654 | 43,721 |
| Steps with the weights of kscript-lang#1054 | 816,387 | 59,590 |

8,000 keys, release build on Linux x64: 29 ms with `putAll`, 1.3 s with a loop of `put`.

- `put` cannot insert in place without losing immutability: it returns a new store while the caller still holds the old one.
- Eviction needs no scan: the first of `order` is the soonest to expire, and `tests/cache_cost.py` holds that.
- A write into a `var` of the type `list<Slot>` checks every item again, so `putAll` works on a list of no written item type and the returned store is checked once. The same loop took 0.4 s before. This is a finding for kscript-lang.

## Checks

`kscript test libraries/kscript-cache`, 6 of 6, and `python3 -B tests/cache_cost.py`.
