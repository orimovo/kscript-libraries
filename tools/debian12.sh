#!/usr/bin/env bash
# Run a build command against Debian 12's C library, glibc 2.36, so the Linux programs start there
# and on anything newer. The runner's own is newer, and a program needs at least the one it was
# linked with. Rust is the runner's, as rust-toolchain.toml pins it. The image gives the linker, the
# library and Python.
# usage: bash tools/debian12.sh COMMAND [ARGUMENT...]
set -euo pipefail

image=buildpack-deps:bookworm@sha256:7b33840603e93b1a5ce7bcca1ea536e8bfcc2c2916f176a361641678fb125e4a
# A runner may pull the pinned image while rustup installs the toolchain.
if [[ ${1:-} == --pull ]]; then exec docker pull "$image"; fi
# Install the pinned toolchain before it is shared. RUSTUP_HOME may be a link outside HOME.
rustc --version >&2
cargo=$(realpath "${CARGO_HOME:-$HOME/.cargo}")
rustup=$(realpath "${RUSTUP_HOME:-$HOME/.rustup}")
settings=()
for name in $(compgen -e | grep -E '^(KSCRIPT_|CARGO_PROFILE_|RUSTFLAGS$)' || true); do settings+=(--env "$name"); done
# Ubuntu's compiler hardens C code by itself and this one does not, so it is
# asked to. What a caller set comes after, and wins.
cflags="-fstack-protector-strong -D_FORTIFY_SOURCE=2${CFLAGS:+ $CFLAGS}"
exec docker run --rm --user "$(id -u):$(id -g)" --workdir "$PWD" \
    --volume "$PWD:$PWD" --volume "$cargo:$cargo" --volume "$rustup:$rustup" \
    --env HOME=/tmp --env CARGO_HOME="$cargo" --env RUSTUP_HOME="$rustup" \
    --env PATH="$cargo/bin:/usr/local/bin:/usr/bin:/bin" --env CFLAGS="$cflags" "${settings[@]}" "$image" "$@"
