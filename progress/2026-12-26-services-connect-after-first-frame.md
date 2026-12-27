# The provider connects after its first frame

| What | Before | After |
| --- | --- | --- |
| Reply to `features`, two PostgreSQL stores that never answer | None, exit at 10.0 s | 0.04 s |

- A site's start log (`say:` lines) no longer waits for a store.
- Without a frame, and with `check`, stores still open at once, so faults show.
- Check: `cargo test --locked --manifest-path services/Cargo.toml starts::`
- Run on macOS arm64. Not run: Linux, Windows.
