# Sign-in fixture waits for its own error record

Run 52523814073 failed the quiet-log check after a deliberately failed GET.
The 0.22.0 host (1b3c0625) sends the 500 before reporting it. A second
worker can answer /seen first. The original CI assertion did not retain
the extra line. A delayed log fixture reproduced that assertion locally.

The fixture now waits up to five seconds for exactly one complete GET /
500 AuthService record per site. Both sets of denied requests still
require an unchanged log, including any unfinished line. No runtime,
identity, session or permission code changed.

Verified with python3.15 -B tests/test_signed_in.py and actionlint
.github/workflows/quick.yml. The full python3.15 -B tests/signed_in.py
CLI PROVIDER fixture passed on macOS arm64 using disposable local services.
Both executables were built offline with cargo build --locked, debug profile,
CARGO_PROFILE_DEV_DEBUG=0, host features host,debug,ide,mcp,fast-build
and services/Cargo.toml. A host built without the CI developer features
did not start the separate local terminal fixture. Hosted Linux still
needs verification.
