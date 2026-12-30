# The key command names the signer in use

`tools/publisher_key.sh` pins `catalog/1354.1` and the digest of its `SHA256SUMS`. It is the signer that the repository variables name, and the first released one that signs `kscript-rights-v1.json`. With the earlier pin, a new key would have set the variables back and the next release would have stopped.

Checked against the release: the digest of `SHA256SUMS`, the four Linux and macOS signers against that list, and the signer in the log of the run that published `catalog/1356.1`.

```sh
cargo build --release --locked --manifest-path registry/Cargo.toml
python3 -B tests/registry.py registry/target/release/kscript-registry PublisherKey
```

Not run: the command itself with a real key.
