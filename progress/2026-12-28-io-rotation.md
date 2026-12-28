# A log file that starts anew (01-078)

`io.appendRotating(name, text, maxBytes:, daily:, keep:)` in kscript/io 0.5.4 renames a full or old file to `name.rotated-<time>` and keeps `keep` of them. It deletes only names of that exact shape. It needs `--read` and `--edit`, and no new right. The file of `--log-file` is not rotated.

It needs the kscript-lang digest of 0.5.4. Holds the commits of pull request 434 (io 0.5.3).

Check: `python3 -B tests/io_files.py KSCRIPT`, with a kscript that reviews 0.5.4. Run on Linux only.
