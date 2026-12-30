# The signer takes a larger catalogue, four more files, and signs packages

One change to `kscript-registry`, so that the owner moves the signer once.

| Point | Behaviour |
| --- | --- |
| Catalogue | Up to 16 MiB, was 4 MiB |
| New files in a release | `kscript-rights-v2.json` (1 MiB), `kscript-packages-v1.json` (16 MiB), `kscript-withdrawn-v1.json` (1 MiB), `kscript-bundle-v1.zip` (32 MiB). Each is listed when it is there |
| Later lists | `kscript-WORD-vNUMBER.json` or `.zip` up to 32 MiB are listed and printed. The index is never one |
| A file that the signer does not know | ⚠️ Stops the signing. Programs, `SHA256SUMS`, `kscript-desktop-*` and `library-*.zip` are published without being signed |
| Packages | `package` and `verify-package` ([registry](../registry/README.md#sign-a-package)) |
| Build limit | `tools/catalog.py` keeps 4 MiB, warning above 3.75 MiB: KScript 0.22.1 takes no more |

```sh
cargo test --locked --manifest-path registry/Cargo.toml
cargo build --locked --release --manifest-path registry/Cargo.toml
python3 -B tests/registry.py registry/target/release/kscript-registry
```

`kscript/http` 0.3.0-rc.18 and `kscript/unicode` 0.1.0 of `catalog/1356.1` give the digest, size and SHA-256 that the security reviewer made with a program of their own.

## Still to do

* ⚠️ Releases use the pinned signer. The owner has to move `KSCRIPT_REGISTRY_SIGNER_*` to a release that holds this one, and only after that can the workflow sign or publish anything new.
* Nothing publishes packages or the new files yet.
* A reviewed way to trust the last signed list after a key replacement is not here.
* Not run: Windows, macOS, the publishing workflow.
