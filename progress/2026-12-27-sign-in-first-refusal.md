# The first refusal of a provider costs what later ones do

27 December 2026. `kscript-services` 0.1.0-rc.40. Ships after KScript 0.18.0.

| Change | Test |
| --- | --- |
| While imported hashes are held, a provider no longer checks each kind once on its own before its first refusal. It keeps what the checks of that refusal took | `cargo test --locked --manifest-path services/Cargo.toml every_refusal_takes_the_same_work` |
