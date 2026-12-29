# A file's creation time (05-027) and waiting for a key (05-007)

- `io.created(name)` gives the time a file was made, under `--read`. A call of its own, so `Info` and older copies of `io` stay as they are. Null where the disk keeps no such time, and in the `app-data` folder handle, which has no `created`.
- `terminal.key(question)` gives the next key, under the `ask` right, as other questions are. Null for piped input. On Windows an arrow sends nothing.

Both need their digests in kscript-lang and a release with them. Builds on the progress bar (libs #429).
