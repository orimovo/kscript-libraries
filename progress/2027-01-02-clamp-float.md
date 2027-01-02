# `clamp` for a float

`kscript/collections` 0.7.0: `x->clamp(low, high)` works on a float as on an int, and `low` above `high` is a `CollectionError`.

## Do not publish yet

One name for two receiver types needs a KScript with that rule ([kscript-lang#1053](https://github.com/orimovo/kscript-lang/pull/1053)). The released KScript refuses the whole library with `KS_DUPLICATE`, so this waits for the release that ships #1053.

With the rule, the type that `check` knows chooses the function. A receiver of no known type, which the int `clamp` took until now, is `KS_TYPE` and needs its type written.

## Checks

With a release build of kscript-lang at 5c2684be (#1053): `kscript test libraries/kscript-collections`, 19 of 19.
