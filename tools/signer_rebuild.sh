#!/usr/bin/env bash
# Build the signer of a tagged commit as a release built it, and compare it byte for byte.
# Runs on a runner without any secret. Takes the commit and the released digest.
set -euo pipefail
git checkout --quiet --detach "$1"
toolchain=$(sed -n 's/^ *RUSTUP_TOOLCHAIN: *\([0-9.]*\)$/\1/p' .github/workflows/ci-companions.yml)
[[ "$toolchain" =~ ^[0-9]+[.][0-9]+[.][0-9]+$ ]]
rustup toolchain install "$toolchain" --profile minimal
# As tools/companions.sh builds what goes out.
RUSTFLAGS="-D warnings" RUSTUP_TOOLCHAIN='' bash tools/debian12.sh cargo "+$toolchain" \
    build --locked --release --manifest-path registry/Cargo.toml --target-dir target/debian12
printf '%s  target/debian12/release/kscript-registry\n' "$2" | sha256sum --check --strict
