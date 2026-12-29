#!/usr/bin/env bash
# Run before fingerprinting, on Apple Silicon producers only. The target is
# included in both compiler and companion identities via CARGO_BUILD_*.
set -euo pipefail
[[ "$RUNNER_OS" == macOS && "$RUNNER_ARCH" == ARM64 ]]
rustup target add x86_64-apple-darwin
echo 'CARGO_BUILD_TARGET=x86_64-apple-darwin' >> "$GITHUB_ENV"
