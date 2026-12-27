The relay can exercise its original deadlines on a test-only KScript host.
Run the commands in examples/relay/README.md to reproduce. Both local VM
and standalone tests passed in one 8.23 second run on macOS ARM64.
The clock job uses a pinned host and the real Linux companion. The released
compiler still runs the original main check. Hosted timing is pending.
