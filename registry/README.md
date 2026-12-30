# Verify a KScript library release

`kscript-registry` is a standalone offline command. It reads local files and never runs the catalogue, VSIX or native binaries. The signed index covers the exact bytes of the catalogue, VSIX, `kscript-rights-v1.json` (the rights of the first-party packages, from [`libraries/rights.json`](../libraries/rights.json)) and optional platform binaries.

⚠️ A `kscript-registry` from before `kscript-rights-v1.json` refuses a release that lists it, also with `catalogue` as the last argument. Update the verifier. A release from a signer of that age has no list of rights.

**Trust setup is explicit.** Obtain the verifier through a trusted software distribution or check its SHA-256 against an independently authenticated pin **before** running it. Provision the publisher's Ed25519 public key and the expected channel and release tag through your trusted release policy. Neither a checksum from the same download nor an unverified copy of the verifier establishes that trust. There is no built-in production key.

The KScript installers do not call this command. A released developer CLI carries the public key and checks the same signature itself: it refuses an unsigned catalogue, and setup refuses a lower signed tag than the installed one. Releases before signing began have no signature, and this command rejects them.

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

## Sign a package

One library version is one file, `package.kspkg`. Its first line is `kscript-package-v1` and the signature, and the rest is the package: the `kscript.json`, `src/index.kscript` and `parts` of the library as the catalogue of a release holds them.

```sh
kscript-registry package kscript-libraries-v1.json kscript/http 0.3.0 "$KSCRIPT_REGISTRY_PUBLIC_KEY" package.kspkg
kscript-registry verify-package package.kspkg kscript/http 0.3.0 "$KSCRIPT_REGISTRY_PUBLIC_KEY"
```

Both print the name, version, `digest`, `size` and `file` digest as one line of JSON. `package` reads the seed from the environment, as `sign` does, and never replaces a file. It signs only what it worked out from the catalogue itself. The signed text is `kscript-package-v1`, the name, version, digest, size and SHA-256 of the package bytes, each on its own line.

## The signer that releases use

[`signer.json`](signer.json) names it: the release tag, the digest of its `SHA256SUMS` and that of the Linux x64 program. The release job reads the file of the commit that it releases, and `tools/publisher_key.sh` reads the same one.

| What | How |
| --- | --- |
| A release with a changed signer | `python3 -B tools/signer_pin.py write catalog/N.M` writes the file from that release. Commit it alone, in a pull request like any other. Until then the runs say in their summary that the source differs |
| A pull request that changes the file | The job `signer-pin` rebuilds the program from the tagged commit, without any secret, and compares it byte for byte. The commit must be on main, the tag not older, and nothing else changed. A push to main is compared with the commit before it, and the checking programs are those of that base |
| Going back to an older signer | Say `"goesBackFrom": "<the tag in the file now>"` in the file |
| While the variables exist | After merging a new pin, set `KSCRIPT_REGISTRY_SIGNER_TAG` and `_SHA256` in the repository's Actions variables. The release job prints both values when they differ |

## Publish packages

The job `lists` of libraries.yml works out the lists of a release without any key ([tools/publish.py](../tools/publish.py)). The job `publish` then signs each package with the pinned signer, in the one step that has the key, checks each against the list, publishes the releases, and signs the index.

| What | Rule |
| --- | --- |
| `pkg/<slug>/<version>` | One release for each library version, with `package.kspkg`. ⚠️ A version that exists with other files fails the run: bump it |
| Lists | `kscript-packages-v1.json`, `kscript-withdrawn-v1.json`, `kscript-rights-v2.json` and `kscript-bundle-v1.zip` go on from those of the last signed release. ⚠️ The bundle stores its entries without compression, which KScript cannot read |
| Rights | A version keeps the rights that `libraries/rights.json` gave it when it was published, none included. ⚠️ A right added or removed later does not change a published version: unlike `kscript-rights-v1.json`, only a withdrawal takes it away |
| `libraries/withdrawn.json` | `[{"name": "kscript/x", "version": "1.0.0", "reason": "..."}]` withdraws a version for good: no rights, and it stays listed. ⚠️ The reason is one line of at most 500 bytes, with no control, direction or invisible characters |
| Rights names | ⚠️ Only `edit`, `handlers`, `listen`, `service` and `write`, which released versions of KScript know |
| `kscript-newest-v1` | On the branch `release/newest`, written after everything else, at `https://raw.githubusercontent.com/orimovo/kscript-libraries/refs/heads/release/newest/kscript-newest-v1`. One that the publisher did not sign is written again |
| One release at a time | The job publishes nothing if another release appeared since the lists were made, and stops if the signed index leaves a list out. Lists never start empty again once a release had them |
| A run that cannot publish | The job `lists` works everything out and writes a dry run into its summary: the releases it would create, list sizes, API calls and minutes |
| A run that stopped | It leaves the package releases it published, which nothing lists yet, and at most one draft. No catalogue release and no newest file change. Use **Re-run all jobs**, not only the failed ones, because the lists have to be worked out again: published releases stay, the draft is deleted, the rest follows |
| `registry/replaced-key.json` | After a key replacement, in a reviewed change: `{"tag": "catalog/N.M", "sha256": "<of its index>", "publicKey": "<the old key>"}`. The lists are taken from that one. Remove the file after the release: the next run stops while it is there |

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

A catalogue can be 16 MiB. The signer also lists these files when the folder has them: `kscript-rights-v1.json`, `kscript-rights-v2.json` (1 MiB), `kscript-packages-v1.json` (16 MiB), `kscript-withdrawn-v1.json` (1 MiB) and `kscript-bundle-v1.zip` (32 MiB). It also lists, up to 32 MiB, any file named `kscript-WORD-vNUMBER.json` or `.zip`, and prints each such name when it signs, so that a mistyped one is seen. ⚠️ Any other file that is not a program, `SHA256SUMS`, `kscript-desktop-*` or `library-*.zip` stops the signing.

⚠️ Releases use the pinned signer. Until the owner moves `KSCRIPT_REGISTRY_SIGNER_*` to a release that holds this one, a release still takes 4 MiB and `tools/catalog.py` keeps that limit.

Publish both new files alongside the verified release. The signature is 64 raw Ed25519 bytes over the exact compact UTF-8 index, including the repository identity, schema version, channel, tag and sorted map of filenames to SHA-256 digests. The existing installer checksum list stays separate. The signer refuses to replace existing outputs.

**Every release requires a verified signature**, previews and manual stable editor updates included. Without a key the publishing job stops and nothing is published.

### Create or replace the key

An administrator of both repositories runs this once, signed in with `gh`:

```sh
bash tools/publisher_key.sh --1password Private
```

`--1password VAULT` keeps a copy in that vault. It is saved and read back before GitHub changes. Leave it out to keep no copy. With several 1Password accounts, set `OP_ACCOUNT` to the right one.

Every run makes a new key, so a run that stopped can leave an unused copy. Keep the one whose name ends with the value of `KSCRIPT_REGISTRY_PUBLIC_KEY`.

| Setting | Where |
| --- | --- |
| Secret `KSCRIPT_REGISTRY_SIGNING_KEY` | `registry-release` environment of this repository. Only `main` can use it |
| `KSCRIPT_REGISTRY_PUBLIC_KEY`, `KSCRIPT_REGISTRY_SIGNER_TAG`, `KSCRIPT_REGISTRY_SIGNER_SHA256` | Variables of this repository |
| The signer: tag and digests | [`signer.json`](signer.json). ⚠️ The two `SIGNER` variables must say the same, or the release stops |
| `KSCRIPT_CATALOGUE_PUBLIC_KEY` | Variable of kscript-lang. Its releases accept only this publisher |

The private key goes straight from memory to 1Password and GitHub. It is never shown or written to a file, and nobody can read it back from GitHub. It is stored there last: if the command stops halfway, nothing can be signed, and the same command repairs it. If it is lost or leaked, run the command with `--replace`, publish a catalogue, raise `catalogue.json` in kscript-lang to it and release KScript. An installed KScript keeps the catalogue it has, and the update brings the new key and catalogue together. A leaked key can sign for older installations until they update. One that took a higher tag from the leaked key refuses the update as a rollback: uninstall it first.

Restrict write access to the variables, the secret and the workflow. CI checks the channel, main ancestry and signer digest before passing the seed to the pinned signer. Automatic pushes may publish a tested ancestor of main. Manual releases still require the exact main tip. Under the publication lock, the workflow checks main again and requires a higher numeric catalogue version from the same commit or a descendant of the most recent published catalogue, including previews. The binary being shipped never receives the seed. The native builds add only their twelve programs, so they cannot replace the catalogue before it is signed. A separate step verifies the complete index against the public pin, channel, tag and staged assets before publication. Missing or partial configuration, mismatched keys or failed verification stop both channels. Previews stay off the latest stable channel.
