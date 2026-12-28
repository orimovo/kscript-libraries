# Fluent checks in kscript/test

28 December. Parity row 14-003 of kscript-lang (cluster K4).

`kscript/test` 0.2.0 adds `matches`, `length`, `has` and `fails`. Check: `kscript test libraries/kscript-test/src/assertions.test.kscript`.

Not in this change, because they need a KScript release after 0.18.0: a retry add-on with a wait (01-054, 14-143), `test.socket` (05-063) and a close reason in `kscript/socket` (05-062). Not started: log providers (05-072, 06-074, 11-021), a function for `ai.fake` (11-039), SHA-256 of a binary file (05-039).
