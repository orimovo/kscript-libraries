# Verify a KScript library release

`kscript-registry` is a standalone offline command. It reads local files and never runs the catalogue, VSIX or native binaries. The signed index covers the exact bytes of the catalogue, VSIX and optional platform binaries.

**Trust setup is explicit.** Obtain the verifier through a trusted software distribution or check its SHA-256 against an independently authenticated pin **before** running it. Provision the publisher's Ed25519 public key and the expected channel and release tag through your trusted release policy. Neither a checksum from the same download nor an unverified copy of the verifier establishes that trust. There is no built-in production key.

The default KScript installers check `SHA256SUMS` and compatibility. They do not call this verifier or enforce its rollback protection. An unsigned preview can still use that installer. The command below rejects any release without a valid signature.

## Check a download

Use a fresh, private download directory. Download `kscript-registry-v1.json`, `kscript-registry-v1.sig`, `kscript-libraries-v1.json` and `kscript-ide.vsix` from the same release. For this Linux x64 example also download `kscript-services-linux-x64`. Supply the independently trusted tag and key in the environment.

```sh
kscript-registry verify ./download prerelease "$KSCRIPT_LIBRARIES_TAG" \
    "$KSCRIPT_REGISTRY_PUBLIC_KEY" "$HOME/.kscript/registry" kscript-services-linux-x64
```

* Use `stable` or `prerelease`. Tags have the exact form `catalog/NUMBER.ATTEMPT`, with both numbers positive.
* Use `catalogue` as the last argument for just the catalogue and VSIX. A platform filename adds that one binary. Omit the last argument to check **every** listed file, which requires a complete download.
* A zero exit status and the printed filenames identify the checked files. Keep them private until use. Do not use additional files on the strength of a partial check. A later download by the installer is a separate operation.

Keep the state directory outside the download, private to the installing user and persistent across updates. Verification locks and updates a separate receipt per channel after all selected checks succeed. It rejects a lower numeric run or attempt and rejects different signed contents under an accepted tag. Rechecking the same release is safe. Deleting or restoring old state loses that history. An exact trusted tag matters on first use and when a mirror withholds newer releases.

For key rotation, authenticate the new pin independently, retire the old pin, retain the state directory and require a newer release tag. An offline verifier cannot discover revocations or a newer release on its own.

## Publish from a trusted build

Release maintainers build and test the command in CI. It requires no Python, compiler, package hook or system OpenSSL on the end user's machine.

```sh
cargo build --locked --release --manifest-path registry/Cargo.toml
python3 -B tests/registry.py registry/target/release/kscript-registry
```

Provision a dedicated random 32-byte Ed25519 seed as 64 hex characters in the protected signing environment's `KSCRIPT_REGISTRY_SIGNING_KEY`. Run `kscript-registry public-key` there to derive the 64-character hex public pin. Compare the pin to the approved value before publication. Keep the secret out of build jobs, command arguments, logs, artifacts and the repository. Tests use fresh disposable keys.

Stage the tested catalogue and VSIX in an otherwise clean release directory. For each included native tool, stage the complete six-file set named `kscript-{services,registry}-{linux,macos,windows}-{x64,arm64}` with `.exe` on Windows only. After verifying the build artifacts, inject the seed only for the signing step. Use a separate verification step without the seed.

```sh
kscript-registry sign ./release "$CHANNEL" "$TAG" "$KSCRIPT_REGISTRY_PUBLIC_KEY"
kscript-registry verify ./release "$CHANNEL" "$TAG" "$KSCRIPT_REGISTRY_PUBLIC_KEY" "$RUNNER_TEMP/registry-state"
```

Publish both new files alongside the verified release. The signature is 64 raw Ed25519 bytes over the exact compact UTF-8 index, including the repository identity, schema version, channel, tag and sorted map of filenames to SHA-256 digests. The existing installer checksum list stays separate. The signer refuses to replace existing outputs. Keep unsigned previews clearly identified when no key has been provisioned.

**Stable releases require a verified signature**, including manual stable editor updates. Protect the `registry-release` GitHub environment and scope the `KSCRIPT_REGISTRY_SIGNING_KEY` secret to it. Set `KSCRIPT_REGISTRY_PUBLIC_KEY` to the approved public pin. Set `KSCRIPT_REGISTRY_SIGNER_TAG` and `KSCRIPT_REGISTRY_SIGNER_SHA256` to an independently approved earlier catalogue tag and Linux x64 signer digest. Restrict write access to these variables, the secret and the workflow.

CI checks the channel, current branch head and signer digest before passing the seed to the pinned signer. The binary being shipped never receives the seed. A separate step verifies the complete index against the public pin, channel, tag and staged assets before publication. Partial configuration, mismatched keys or failed verification stop both channels. Only a prerelease with all four signing settings absent can ship as an **unsigned preview**. Signed and unsigned previews both stay off the latest stable channel.
