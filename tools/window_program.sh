#!/usr/bin/env bash
# Test the window program and build it for a release. Needs RUNNER_OS.
# It leaves target-artifacts/kscript-desktop-PLATFORM.
#   bash tools/window_program.sh linux-x64
set -euo pipefail
platform=$1
manifest=desktop/Cargo.toml
lint_window() {
  cargo clippy --locked --all-targets --manifest-path "$manifest" -- -D warnings
}
test_window() {
  cargo test --locked --no-fail-fast --manifest-path "$manifest"
}
check_window() {
  lint_window || return $?
  test_window
}
case "${2:-}" in
  --check-only) check_window; exit 0 ;;
  --lint-only) lint_window; exit 0 ;;
  --test-only) test_window; exit 0 ;;
esac
build=(cargo build --locked --release --manifest-path "$manifest" --target-dir target/window)
build_window() {
  if [[ "$RUNNER_OS" == Linux ]]; then
    # The runner's C library is newer than that of many computers.
    local toolchain=$RUSTUP_TOOLCHAIN
    RUSTUP_TOOLCHAIN='' bash tools/debian12.sh cargo "+$toolchain" "${build[@]:1}"
  else
    "${build[@]}"
  fi
}
ext=""
if [[ "$RUNNER_OS" == Windows ]]; then ext=.exe; fi
binary="target/window/${CARGO_BUILD_TARGET:+$CARGO_BUILD_TARGET/}release/kscript-desktop$ext"
if [[ ${NATIVE_MODE:-} == restored ]]; then
  binary="prebuilt-native/kscript-desktop-$platform$ext"
  if [[ ${2:-} != --build-only ]]; then check_window; fi
elif [[ ${NATIVE_MODE:-} == save || ( "$RUNNER_OS" != Linux && ${2:-} == --build-only ) ]]; then
  build_window
else
  # Independent target directories. Overlap the single-unit release link
  # with Clippy and the tests, then require both before copying the binary.
  build_window &
  release=$!
  status=0
  check_window || status=$?
  wait "$release"
  if (( status )); then exit "$status"; fi
fi
mkdir -p target-artifacts
cp "$binary" "target-artifacts/kscript-desktop-$platform$ext"
if [[ "$RUNNER_OS" == Linux && ${NATIVE_MODE:-} != save ]]; then
  bash tools/debian12_check.sh "target-artifacts/kscript-desktop-$platform"
fi
