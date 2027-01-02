# Entries with their names

Gap A-77: `filterEntries` and `mapEntries` of kscript/collections give the
callback the name and the value. `filterValues` and `mapValues` are unchanged.

`clamp` stays twice for now: kscript/math has the float one and
kscript/collections the int one. One `clamp` for both needs one name for several
receiver types (kscript-lang #1053).

Check: `kscript test libraries/kscript-collections/src/collections.test.kscript`.
