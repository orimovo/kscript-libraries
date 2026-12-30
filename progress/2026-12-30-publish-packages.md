# Each library version gets a release of its own

The publishing job publishes `pkg/<slug>/<version>` releases, signs the lists and the bundle, and names the newest catalogue release at a fixed address, as contract v2 says ([rules](../registry/README.md#publish-packages)).

| Kept as before | How |
| --- | --- |
| One step has the signing key, and only the pinned signer gets it | That step also signs the packages |
| The publishing job runs no file of the repository | The lists come from a job without keys, with their digests. Publishing is shell in the job |
| No conditional step | `newest` looks at what the release step did |

```sh
cargo build --release --locked --manifest-path registry/Cargo.toml
python3 -B tests/publish.py registry/target/release/kscript-registry
python3 -B tests/registry.py registry/target/release/kscript-registry
```

Run here: both tests, which run the shell of the job with the real signer and stand-ins for `gh` and `curl`, and the lists for the 111 libraries of this tree: packages list 43 KB, rights 3 KB, bundle 3.3 MB (its entries are stored, not compressed).

## Before this can land

⚠️ The owner has to move `KSCRIPT_REGISTRY_SIGNER_*` to `catalog/1364.1` or later: the older signer has no `package` command.

## Not run

* Nothing against GitHub: releases, drafts, the pauses, its limits and the `release/newest` branch are stand-ins in the tests.
* The first run creates 111 releases with 8 seconds after each, about 20 minutes.
