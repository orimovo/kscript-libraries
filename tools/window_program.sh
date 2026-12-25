#!/usr/bin/env bash
# Test the window program and build it for a release. Needs RUNNER_OS.
# It leaves target-artifacts/kscript-desktop-PLATFORM.
#   bash tools/window_program.sh linux-x64
set -euo pipefail
platform=$1
manifest=desktop/Cargo.toml
cargo clippy --locked --all-targets --manifest-path "$manifest" -- -D warnings
cargo test --locked --no-fail-fast --manifest-path "$manifest"
build=(cargo build --locked --release --manifest-path "$manifest" --target-dir target/window)
ext=""
case "$RUNNER_OS" in
  # The runner's C library is newer than that of many computers.
  Linux) RUSTUP_TOOLCHAIN='' bash tools/debian12.sh cargo "+$RUSTUP_TOOLCHAIN" "${build[@]:1}" ;;
  Windows) ext=.exe; "${build[@]}" ;;
  *) "${build[@]}" ;;
esac
mkdir -p target-artifacts
cp "target/window/release/kscript-desktop$ext" "target-artifacts/kscript-desktop-$platform$ext"
if [[ "$RUNNER_OS" == Linux ]]; then
  bash tools/debian12_check.sh "target-artifacts/kscript-desktop-$platform"
fi
