# A warning fails CI

27 December, branch `fix/warnings-gate`.

- `tools/companions.sh` sets `RUSTFLAGS="-D warnings"`, so the services and the registry build and test with it on every system. `tools/debian12.sh` hands it into its container.
- The `tests` job of the PR checks runs `cargo clippy -- -D warnings` for both. The window program already had it.

Ran: both Clippy runs, clean on 1.91.1. No permission or secret step moved. No new job; the PR `tests` job takes a minute or two more.
