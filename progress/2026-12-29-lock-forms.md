# Library tests with both forms of lock

kscript-lang#827 changes what a lock holds, and the committed locks have the old form. The tests now pass with KScript main and with that change. `kscript/routes` 0.6.0-rc.29: its test is part of the package. No library code changed.

| Under the new form | What the tests do |
| --- | --- |
| A committed lock of the old form is refused with `--locked` | [`tests/locks.py`](../tests/locks.py) writes a new one in the copy that the test works in. A committed lock of the same form is kept as it is, so a stale one still fails |
| A run without `--locked` takes a change of a package | `tests/settings.py` asks with `--locked` |
| A change of rights needs no new lock | `tests/reload.py` expects the restart at once |
| A lock records no exports and no addresses | `tests/website.py` and `tests/signed_in.py` look for them only in the old form |
| A second name of a file is refused with 503 | `tests/file_answers.py` takes that for `hard.txt` only, and still no byte of the file |

Remove `tests/locks.py` and commit new locks once no tested compiler writes the old form.
