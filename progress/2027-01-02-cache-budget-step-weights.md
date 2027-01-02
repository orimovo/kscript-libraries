# The step budget of the cache cost check

[kscript-lang#1054](https://github.com/orimovo/kscript-lang/pull/1054) counts the work of built-ins in steps. In `tests/cache_cost.py`, 500 new keys on a full store of 256 entries take 751,952 steps with it and 181,883 on `kscript-lang` main (bfff24d0), measured on Linux. The budget at 256 entries goes from 500,000 to 1,000,000, so that a doubling is still seen. The one at 32 entries stays (145,873 before, 214,843 now, budget 400,000).

The count includes the copy of the store that a put makes. The repair of the scan that a put on a full store does is not part of this.

Check: `python3 -B tests/cache_cost.py /path/to/kscript`, run with a build of kscript-lang#1054. The budget is only higher than before, so a build without the change passes too.
