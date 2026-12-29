# Overlap service setup with verified host reuse

In [the first successful signed reuse run](https://github.com/orimovo/kscript-libraries/actions/runs/52516725724/attempts/2),
discovery finished at 16 seconds, host at 40 and the native service at 55.
Worker 0 spent 59 seconds preparing Redis and the service gate finished at
255 seconds. Start setup at discovery. Keep all three artifact checks,
the Scurry receipts and every final dependency. This can increase idle time
on a cold build. Compare worker wait and combined runner minutes with the
[previous start policy](2026-12-29-shard-starts.md).

Run `python3 -B tests/cut_release.py` for dependency and handoff assertions.
Check workflow syntax with `actionlint -shellcheck='' .github/workflows/libraries.yml`.
