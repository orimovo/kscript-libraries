# Keep Intel companion targets across Python driver edits

[Run #492](https://github.com/orimovo/kscript-libraries/actions/runs/52560166587)
saved an Intel test target. The next [run on #493](https://github.com/orimovo/kscript-libraries/actions/runs/52562028408)
changed a progress note and `tests/passkeys.py`. The Rust dependencies hit
but the full target missed. Compiling the service tests took 3m41s.

At `b23b3eb` neither crate compiles top-level Python test drivers. The cache key
keeps both crates, external Rust tests, embedded files including SQLite and
JSON fixtures, workflows, toolchain and runner settings. A change to either
crate, external Rust tests or Cargo configuration restores the full key until
the reads are reviewed again. The Python files keep their checkout timestamps.
Cargo still checks dependencies and all harnesses run. Shipping is unchanged.

Reproduce the key and timestamp regression with
`python3 -B tests/test_pr_native.py Native.test_intel_harness_skips_only_reviewed_python_drivers`.
The old key differed. The fixed key matched and a changed Rust module
which embeds a Python file brought that driver back into the key.

On Apple Silicon with Rust 1.91.1, `RUSTFLAGS=-D warnings` and offline crates,
the #492 services and registry release harnesses took 40.02s and 5.45s to
compile. After checking out the #493 inputs, touching the sources, restoring
both release targets from tar and running `intel_cache.py prepare` with the
matching key, `cargo test --offline --locked --release --no-run` reported
0.85s and 0.16s with neither crate rebuilt. The replay used the new key
logic on both revisions and substituted the Command Line Tools SDK build
version for the unavailable Xcode version. Hosted Intel timing remains open.
The first new key requires a fresh save.
