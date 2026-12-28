# Branch service and desktop jobs

Group the six service workers with their existing build and the three
desktop workers under a separate call. Both calls depend only on start.
Keep the pinned compiler, same-attempt downloads, carry-on switch, database
fixtures and original job IDs for cache compatibility. Package checks and
the Linux companion still start independently. Verify with actionlint,
tests/cut_release.py and the Branch tests run.
