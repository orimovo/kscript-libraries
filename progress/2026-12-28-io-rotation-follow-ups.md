# Rotation refuses what it cannot do safely (01-078)

kscript/io 0.5.5: `appendRotating` refuses with `RotationRefused` when `--read` and `--edit` give different folders, or when a due file is in a folder too full to list. It writes and renames nothing then. The README says that two workers with a low `keep` can delete early.

It needs the kscript-lang digest of 0.5.5. Check: `python3 -B tests/io_files.py KSCRIPT`. Run on Linux only.
