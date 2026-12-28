# The editor reads a failed check again

28 December 2026. `kscript check` exits 1 when it finds mistakes. The extension
read only 2 and 3, so with the newest `kscript` "Check file" and "Check project"
failed instead of listing them. It reads all three now. The docs colouring also
has the current grammar.

Checked with `tests/ide/check.py --editor` and `tests/ide/grammar.py` on Linux.
