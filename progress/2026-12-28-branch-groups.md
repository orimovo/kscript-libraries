# Branch service and desktop jobs

Group the six service workers with their existing build and the three
desktop workers under a separate call. Both calls depend only on start.
Keep the pinned compiler, same-attempt downloads, carry-on switch, database
fixtures and original job IDs for cache compatibility. Package checks and
the Linux companion still start independently. Verify with actionlint,
tests/cut_release.py and the Branch tests run.

The Windows ARM64 desktop job 161674540224 spent 36 seconds in app_files.py
before installing Mesa. With a prebuilt host and MSYS2, run the private
file fixture in parallel with graphics setup and interactive checks, as
on macOS. Keep every real window in sequence and join the file check.
The fixture in tests/test_list.py Windows returned 8 before overlap and
propagated the expected 7 afterward. All five Windows cases and ShellCheck
passed locally. Hosted timing remains to be measured.
