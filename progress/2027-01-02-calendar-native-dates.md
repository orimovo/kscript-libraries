# Native dates in kscript/calendar

`kscript/calendar` 0.1.0-rc.8, row R-3: the functions that take a `Date` or a `DateTime` also take `date` or `datetime`, and give native values back. New: `dayOfMonth`, `dayOfYear`, `quarter`, `week`, `isWeekend`. The first parameter of the overloaded functions is now `self`, as one name for two receivers needs.

## Do not publish yet

It needs a KScript with one name for several receivers ([kscript-lang#1053](https://github.com/orimovo/kscript-lang/pull/1053)). The released KScript refuses the library, so this waits for the release that ships it.

## What callers must change

A record written in place, a bare `null` or a value of no known type no longer reaches these functions (`KS_TYPE`), and a name with two forms cannot be passed as a value. `kscript/timezone` 0.1.0-rc.3 has one such record, now typed.

## Checks

With a release build of kscript-lang at 3b57e15d (#1053): calendar 31 of 31, document 21 of 21, job 2 of 2; `check` of clock and timezone passes. Report and schedule have no unit tests and were not compiled, as their host grants are not set up here.
